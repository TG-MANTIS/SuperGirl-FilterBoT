"""
Core Channel & Group Indexing Module
Allows administrators and moderators to securely index media files from target
channels or groups into the filter database with live progress tracking and cancellation support.
"""

import logging
import asyncio
import re
from pyrogram import Client, filters, enums
from pyrogram.errors import FloodWait
from pyrogram.errors.exceptions.bad_request_400 import (
    ChannelInvalid,
    ChatAdminRequired,
    UsernameInvalid,
    UsernameNotModified,
)
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from info import ADMINS, INDEX_REQ_CHANNEL as LOG_CHANNEL
from database.ia_filterdb import save_file
from utils import temp

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
logger.info("plugins.index module loaded successfully.")

lock = asyncio.Lock()

LINK_REGEX = re.compile(
    r"^(https?://)?(t\.me|telegram\.me|telegram\.dog)/(c/)?(\d+|[a-zA-Z_0-9]+)/(\d+)$"
)


def _is_admin(user_id: int | None) -> bool:
    """Check if a Telegram user ID is authorized as an admin."""
    if not user_id:
        return False
    if isinstance(ADMINS, (list, tuple, set)):
        return user_id in ADMINS
    return user_id == ADMINS


def _has_forward_metadata(message) -> bool:
    """Return True if the message carries any forwarding attribute across Pyrogram v2 fields."""
    return any(
        getattr(message, attr, None) is not None
        for attr in ("forward_from", "forward_from_chat", "forward_origin", "forward_sender_name")
    )


def _extract_forward_source(message):
    """
    Extract (chat_id_or_username, message_id, username) from forward_from_chat
    or Pyrogram v2 forward_origin when available.
    """
    fwd_chat = getattr(message, "forward_from_chat", None)
    if fwd_chat and getattr(fwd_chat, "type", None) == enums.ChatType.CHANNEL:
        msg_id = getattr(message, "forward_from_message_id", None)
        uname = getattr(fwd_chat, "username", None)
        cid = uname or getattr(fwd_chat, "id", None)
        return cid, msg_id, uname

    fwd_origin = getattr(message, "forward_origin", None)
    if fwd_origin is not None:
        origin_chat = getattr(fwd_origin, "chat", None) or getattr(fwd_origin, "sender_chat", None)
        origin_msg_id = getattr(fwd_origin, "message_id", None)
        if origin_chat:
            uname = getattr(origin_chat, "username", None)
            cid = uname or getattr(origin_chat, "id", None)
            return cid, origin_msg_id, uname

    return None, None, None


@Client.on_callback_query(filters.regex(r"^index"))
async def index_callback_handler(client: Client, query):
    """Handle callback queries for accepting, rejecting, or cancelling indexing tasks."""
    if query.data.startswith("index_cancel"):
        temp.CANCEL = True
        return await query.answer("⚠️ Indexing process cancelled by admin.", show_alert=True)

    parts = query.data.split("#")
    if len(parts) < 5:
        return await query.answer("⚠️ Invalid callback data.", show_alert=True)

    _, action_type, chat_id_str, last_msg_id_str, requester_user_id = parts[:5]

    if action_type == "reject":
        try:
            await query.message.delete()
        except Exception:
            pass
        try:
            await client.send_message(
                int(requester_user_id),
                f"❌ <b>Your index submission for chat <code>{chat_id_str}</code> has been declined by our moderators.</b>",
                reply_to_message_id=int(last_msg_id_str),
                parse_mode=enums.ParseMode.HTML,
            )
        except Exception:
            pass
        return await query.answer("Rejected.")

    if lock.locked():
        return await query.answer(
            "⚠️ Another indexing task is currently running. Please wait until it completes.",
            show_alert=True,
        )

    status_message = query.message
    await query.answer("⏳ Initializing indexing queue...", show_alert=True)

    if not _is_admin(int(requester_user_id)):
        try:
            await client.send_message(
                int(requester_user_id),
                f"✅ <b>Your index submission for chat <code>{chat_id_str}</code> has been accepted by our moderators and will be processed soon.</b>",
                reply_to_message_id=int(last_msg_id_str),
                parse_mode=enums.ParseMode.HTML,
            )
        except Exception:
            pass

    try:
        await status_message.edit_text(
            "🚀 <b>Starting Database Indexing...</b>\n<i>Please wait while files are being fetched.</i>",
            reply_markup=InlineKeyboardMarkup(
                [[InlineKeyboardButton("❌ Cancel Indexing", callback_data="index_cancel")]]
            ),
            parse_mode=enums.ParseMode.HTML,
        )
    except Exception:
        pass

    try:
        resolved_chat_target = int(chat_id_str)
    except ValueError:
        resolved_chat_target = chat_id_str

    await index_files_to_db(int(last_msg_id_str), resolved_chat_target, status_message, client)


@Client.on_message(filters.private & filters.incoming, group=-1)
async def request_index_handler(client: Client, message):
    """Receive channel/group links or forwarded channel messages and initiate an index request."""
    sender_id = message.from_user.id if message.from_user else None
    # Log every incoming PM message before filtering so we can trace forwarded media
    logger.info(
        f"PM message arrived in index.py: user={sender_id}, text={bool(message.text)}, "
        f"fwd_from_chat={getattr(message, 'forward_from_chat', None)}, "
        f"fwd_origin={getattr(message, 'forward_origin', None)}"
    )

    is_link = bool(message.text and LINK_REGEX.match(message.text.strip()))
    is_fwd = _has_forward_metadata(message)

    if not (is_link or is_fwd):
        return

    logger.info(
        f"Index handler triggered in PM by user={sender_id} (is_link={is_link}, is_fwd={is_fwd})"
    )

    chat_id = None
    last_msg_id = None
    fwd_username = None

    if is_link:
        match = LINK_REGEX.match(message.text.strip())
        raw_chat = match.group(4)
        last_msg_id = int(match.group(5))
        if raw_chat.isdigit():
            chat_id = int("-100" + raw_chat)
        else:
            chat_id = raw_chat
    else:
        chat_id, last_msg_id, fwd_username = _extract_forward_source(message)
        if not chat_id or not last_msg_id:
            return await message.reply(
                "⚠️ <b>Could not read source channel info from this forwarded message.</b>\n"
                "Please send the <b>channel message link</b> instead (e.g. <code>https://t.me/c/.../...</code>).",
                parse_mode=enums.ParseMode.HTML,
            )

    try:
        await client.get_chat(chat_id)
    except ChannelInvalid:
        return await message.reply(
            "❌ <b>Private channel/group detected! Please make me an administrator there before indexing.</b>",
            parse_mode=enums.ParseMode.HTML,
        )
    except (UsernameInvalid, UsernameNotModified):
        return await message.reply(
            "❌ <b>Invalid username or link specified!</b>",
            parse_mode=enums.ParseMode.HTML,
        )
    except Exception as err:
        logger.exception(err)
        return await message.reply(
            f"❌ <b>Error occurred while checking chat:</b> <code>{err}</code>",
            parse_mode=enums.ParseMode.HTML,
        )

    try:
        sample_msg = await client.get_messages(chat_id, int(last_msg_id))
    except Exception:
        return await message.reply(
            "❌ <b>Access denied! Please ensure I am added as an administrator in that target channel.</b>",
            parse_mode=enums.ParseMode.HTML,
        )

    if not sample_msg or getattr(sample_msg, "empty", False):
        return await message.reply(
            "❌ <b>Target message is empty or inaccessible. Make sure I have proper admin rights.</b>",
            parse_mode=enums.ParseMode.HTML,
        )

    if _is_admin(sender_id):
        action_buttons = [
            [
                InlineKeyboardButton(
                    "✅ Yes, Start Index",
                    callback_data=f"index#accept#{chat_id}#{last_msg_id}#{sender_id}",
                )
            ],
            [
                InlineKeyboardButton("❌ Close", callback_data="close_data"),
            ],
        ]
        return await message.reply(
            f"📌 <b>Do you want to index this channel/group?</b>\n\n"
            f"💬 <b>Chat ID / Username:</b> <code>{chat_id}</code>\n"
            f"🔢 <b>Last Message ID:</b> <code>{last_msg_id}</code>",
            reply_markup=InlineKeyboardMarkup(action_buttons),
            parse_mode=enums.ParseMode.HTML,
        )

    if isinstance(chat_id, int):
        try:
            invite_obj = await client.create_chat_invite_link(chat_id)
            chat_invite_link = invite_obj.invite_link
        except ChatAdminRequired:
            return await message.reply(
                "❌ <b>I need the 'Generate Invite Link' administrator permission in that chat to process this request.</b>",
                parse_mode=enums.ParseMode.HTML,
            )
    else:
        chat_invite_link = f"@{fwd_username or chat_id}"

    moderator_buttons = [
        [
            InlineKeyboardButton(
                "✅ Accept Index",
                callback_data=f"index#accept#{chat_id}#{last_msg_id}#{sender_id}",
            )
        ],
        [
            InlineKeyboardButton(
                "❌ Reject Index",
                callback_data=f"index#reject#{chat_id}#{message.id}#{sender_id}",
            ),
        ],
    ]

    requester_mention = message.from_user.mention if message.from_user else "Unknown User"
    log_channel_text = (
        f"📥 <b>#IndexRequest Received</b>\n\n"
        f"👤 <b>Requested By:</b> {requester_mention} (<code>{sender_id}</code>)\n"
        f"💬 <b>Chat ID / Username:</b> <code>{chat_id}</code>\n"
        f"🔢 <b>Last Message ID:</b> <code>{last_msg_id}</code>\n"
        f"🔗 <b>Invite Link:</b> {chat_invite_link}"
    )

    try:
        await client.send_message(
            LOG_CHANNEL,
            log_channel_text,
            reply_markup=InlineKeyboardMarkup(moderator_buttons),
            parse_mode=enums.ParseMode.HTML,
        )
    except Exception as err:
        logger.error(f"Failed to send index request to log channel: {err}")

    await message.reply(
        "✅ <b>Thank you for your contribution! Please wait for our moderators to review and verify your request.</b>",
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_message(filters.command("setskip") & filters.user(ADMINS))
async def set_skip_number_handler(client: Client, message):
    """Set the starting offset (skip number) for file indexing operations."""
    if " " in message.text:
        _, skip_value = message.text.split(" ", 1)
        try:
            skip_int = int(skip_value.strip())
        except ValueError:
            return await message.reply(
                "❌ <b>Please provide a valid numeric value for skip offset!</b>",
                parse_mode=enums.ParseMode.HTML,
            )

        temp.CURRENT = skip_int
        await message.reply(
            f"✅ <b>Successfully set indexing skip offset to:</b> <code>{skip_int}</code>",
            parse_mode=enums.ParseMode.HTML,
        )
    else:
        await message.reply(
            "❌ <b>Please provide a number! Usage:</b> <code>/setskip 100</code>",
            parse_mode=enums.ParseMode.HTML,
        )


async def index_files_to_db(lst_msg_id, chat, status_msg, client):
    """Iterate through channel messages and index media files into the database."""
    total_files_saved = 0
    duplicate_count = 0
    error_count = 0
    deleted_count = 0
    no_media_count = 0
    unsupported_count = 0

    async with lock:
        try:
            start_offset = getattr(temp, "CURRENT", 0) or 0
            current_message_index = start_offset
            temp.CANCEL = False

            async for msg_item in client.iter_messages(chat, lst_msg_id, start_offset):
                if temp.CANCEL:
                    cancel_report = (
                        f"⚠️ <b>Indexing Process Cancelled Successfully!</b>\n\n"
                        f"💾 <b>Saved Files:</b> <code>{total_files_saved}</code>\n"
                        f"🔄 <b>Duplicates Skipped:</b> <code>{duplicate_count}</code>\n"
                        f"🗑️ <b>Deleted Messages Skipped:</b> <code>{deleted_count}</code>\n"
                        f"🚫 <b>Non-Media Skipped:</b> <code>{no_media_count + unsupported_count}</code> (Unsupported: <code>{unsupported_count}</code>)\n"
                        f"❌ <b>Errors Occurred:</b> <code>{error_count}</code>"
                    )
                    try:
                        await status_msg.edit_text(cancel_report, parse_mode=enums.ParseMode.HTML)
                    except Exception:
                        pass
                    return

                current_message_index += 1

                if current_message_index % 20 == 0:
                    cancel_markup = InlineKeyboardMarkup(
                        [[InlineKeyboardButton("❌ Cancel Indexing", callback_data="index_cancel")]]
                    )
                    progress_text = (
                        f"📊 <b>Indexing in Progress...</b>\n\n"
                        f"🔍 <b>Fetched Messages:</b> <code>{current_message_index}</code>\n"
                        f"💾 <b>Successfully Saved:</b> <code>{total_files_saved}</code>\n"
                        f"🔄 <b>Duplicates Skipped:</b> <code>{duplicate_count}</code>\n"
                        f"🗑️ <b>Deleted Skipped:</b> <code>{deleted_count}</code>\n"
                        f"🚫 <b>Non-Media Skipped:</b> <code>{no_media_count + unsupported_count}</code> (Unsupported: <code>{unsupported_count}</code>)\n"
                        f"❌ <b>Errors:</b> <code>{error_count}</code>"
                    )
                    try:
                        await status_msg.edit_text(
                            progress_text,
                            reply_markup=cancel_markup,
                            parse_mode=enums.ParseMode.HTML,
                        )
                    except FloodWait as fw:
                        await asyncio.sleep(fw.value)
                    except Exception:
                        pass

                if getattr(msg_item, "empty", False):
                    deleted_count += 1
                    continue
                if not getattr(msg_item, "media", None):
                    no_media_count += 1
                    continue
                if msg_item.media not in [
                    enums.MessageMediaType.VIDEO,
                    enums.MessageMediaType.AUDIO,
                    enums.MessageMediaType.DOCUMENT,
                ]:
                    unsupported_count += 1
                    continue

                media_payload = getattr(msg_item, msg_item.media.value, None)
                if not media_payload:
                    unsupported_count += 1
                    continue

                try:
                    media_payload.file_type = msg_item.media.value
                    media_payload.caption = msg_item.caption
                    save_status, save_code = await save_file(media_payload)
                except Exception as save_err:
                    logger.error(f"Error saving file in index loop: {save_err}")
                    error_count += 1
                    continue

                if save_status:
                    total_files_saved += 1
                elif save_code == 0:
                    duplicate_count += 1
                elif save_code == 2:
                    error_count += 1

        except FloodWait as fw:
            logger.warning(f"FloodWait during indexing: sleeping {fw.value}s")
            try:
                await status_msg.edit_text(
                    f"⏳ <b>FloodWait triggered:</b> Waiting <code>{fw.value}</code> seconds...",
                    parse_mode=enums.ParseMode.HTML,
                )
            except Exception:
                pass
            await asyncio.sleep(fw.value)
        except Exception as err:
            logger.exception(err)
            try:
                await status_msg.edit_text(
                    f"❌ <b>Indexing Error Occurred:</b>\n<code>{err}</code>",
                    parse_mode=enums.ParseMode.HTML,
                )
            except Exception:
                pass
        else:
            completion_report = (
                f"✅ <b>Indexing Completed Successfully!</b>\n\n"
                f"💾 <b>Total Files Saved:</b> <code>{total_files_saved}</code>\n"
                f"🔄 <b>Duplicate Files Skipped:</b> <code>{duplicate_count}</code>\n"
                f"🗑️ <b>Deleted Messages Skipped:</b> <code>{deleted_count}</code>\n"
                f"🚫 <b>Non-Media Messages Skipped:</b> <code>{no_media_count + unsupported_count}</code> (Unsupported: <code>{unsupported_count}</code>)\n"
                f"❌ <b>Errors Encountered:</b> <code>{error_count}</code>"
            )
            try:
                await status_msg.edit_text(completion_report, parse_mode=enums.ParseMode.HTML)
            except Exception:
                pass
        finally:
            temp.CURRENT = 0
