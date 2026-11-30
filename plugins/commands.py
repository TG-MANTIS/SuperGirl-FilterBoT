"""
Core Commands Module
Handles bot start workflows, group and private start payloads, force subscription verification,
database assignments, indexed channel lists, file deletion routines, and full settings management.
"""

import os
import logging
import random
import asyncio
import re
import json
import base64
from Script import script
from pyrogram import Client, filters, enums
from pyrogram.errors import ChatAdminRequired, FloodWait, MessageNotModified
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from database.ia_filterdb import Media, get_search_results, get_file_details, unpack_new_file_id
from database.users_chats_db import db
from info import CHANNELS, ADMINS, AUTH_CHANNEL, LOG_CHANNEL, PICS, SET_IMG, BATCH_FILE_CAPTION, CUSTOM_FILE_CAPTION, PROTECT_CONTENT, FORCE_IMG
from utils import get_settings, get_size, is_subscribed, save_group_settings, temp
from database.connections_mdb import active_connection
from plugins.pm_filter import auto_filter

logger = logging.getLogger(__name__)

BATCH_FILES = {}


def _flood_wait_seconds(exc: Exception, default: int = 5) -> int:
    val = getattr(exc, "value", None)
    if val is None:
        val = getattr(exc, "x", default)
    try:
        return max(1, int(val))
    except Exception:
        return default


async def _resolve_bot_username(client: Client) -> str:
    """Safely returns bot username from temp, client.me, or get_me()."""
    if temp.U_NAME:
        return temp.U_NAME
    if getattr(client, "me", None) and getattr(client.me, "username", None):
        temp.U_NAME = client.me.username
        return temp.U_NAME
    me = await client.get_me()
    temp.U_NAME = me.username
    return temp.U_NAME


def _build_file_caption(title: str | None, size_str: str | None, orig_caption: str | None, user_mention: str, user_name: str) -> str:
    """Formats CUSTOM_FILE_CAPTION or falls back to a clean default caption."""
    safe_title = "" if title is None else str(title)
    safe_size = "" if size_str is None else str(size_str)
    safe_orig = "" if orig_caption is None else str(orig_caption)

    if CUSTOM_FILE_CAPTION:
        try:
            formatted = CUSTOM_FILE_CAPTION.format(
                file_name=safe_title,
                file_size=safe_size,
                file_caption=safe_orig,
                user_mention=user_mention,
                user_name=user_name,
            )
            if formatted and formatted.strip():
                return formatted
        except Exception as err:
            logger.exception(f"Error formatting CUSTOM_FILE_CAPTION: {err}")

    if safe_title:
        return f"<code>{safe_title}</code>"
    return safe_orig or "Media File"


def _build_file_keyboard(size_str: str | None) -> InlineKeyboardMarkup:
    """Builds inline keyboard for delivered media files."""
    size_label = size_str if size_str else "N/A"
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton('⌬ Group', url="https://t.me/+iEbhY7mM4oE1OTVl"),
            InlineKeyboardButton('Delete 〆', callback_data='close_data')
        ],
        [
            InlineKeyboardButton(text=f'▣ File Size: {size_label} ▣', callback_data='gxneo')
        ]
    ])


# --------------------------------------------------------------------------- #
#  /start Command Handler (Group & Private Welcome & File Delivery)          #
# --------------------------------------------------------------------------- #

@Client.on_message(filters.command("start") & filters.incoming)
async def start_handler(client: Client, message):
    """
    Handles /start commands across group and private chats, manages user registration,
    force subscription checks, and file/batch delivery.
    """
    bot_username = await _resolve_bot_username(client)

    # Group Start Handler
    if message.chat.type in [enums.ChatType.GROUP, enums.ChatType.SUPERGROUP]:
        buttons = [
            [
                InlineKeyboardButton('ᚐOTT Updatesᚐ', url='https://t.me/cinema_flix_updates'),
                InlineKeyboardButton('ᚐLinks Channelᚐ', url='https://t.me/CFOTTUPDATE')
            ],
            [
                InlineKeyboardButton('ᚐBackup Groupᚐ', url='https://t.me/+iEbhY7mM4oE1OTVl'),
                InlineKeyboardButton('ᚐMain Groupᚐ', url='https://t.me/Mallu_Movie_Hub_Group')
            ],
            [
                InlineKeyboardButton('✘ Close the mean', callback_data='close_data')
            ]
        ]
        reply_markup = InlineKeyboardMarkup(buttons)
        await message.reply(
            script.START_TXT_GROUP.format(
                message.from_user.mention if message.from_user else message.chat.title,
                bot_username,
                temp.B_NAME
            ),
            reply_markup=reply_markup
        )
        await asyncio.sleep(2)
        if not await db.get_chat(message.chat.id):
            total = await client.get_chat_members_count(message.chat.id)
            try:
                await client.send_message(LOG_CHANNEL, script.LOG_TEXT_G.format(message.chat.title, message.chat.id, total, "Unknown"))
            except Exception as err:
                logger.error(f"Group Log Error: {err}")
            await db.add_chat(message.chat.id, message.chat.title)
        return

    # Private User Registration Check
    if message.from_user and not await db.is_user_exist(message.from_user.id):
        await db.add_user(message.from_user.id, message.from_user.first_name)
        try:
            await client.send_message(LOG_CHANNEL, script.LOG_TEXT_P.format(message.from_user.id, message.from_user.mention))
        except Exception as err:
            logger.error(f"User Log Error: {err}")

    # Standard Private Start / No File Payload
    if len(message.command) != 2:
        grpid = await active_connection(str(message.from_user.id)) if message.from_user else None
        settings = await get_settings(int(grpid)) if grpid else None
        start_pic_enabled = settings.get("start_pic", True) if settings else True

        buttons = [
            [
                InlineKeyboardButton('+ Add Me To Group +', url=f'http://t.me/{bot_username}?startgroup=true')
            ],
            [
                InlineKeyboardButton('✘ Close', callback_data='close_data'),
                InlineKeyboardButton('About 〄', callback_data='about')
            ]
        ]
        reply_markup = InlineKeyboardMarkup(buttons)

        if start_pic_enabled:
            await message.reply_photo(
                photo=random.choice(PICS),
                caption=script.START_TXT.format(message.from_user.mention if message.from_user else "Friend", bot_username, temp.B_NAME),
                reply_markup=reply_markup,
                parse_mode=enums.ParseMode.HTML
            )
        else:
            await message.reply_text(
                text=script.START_TXT.format(message.from_user.mention if message.from_user else "Friend", bot_username, temp.B_NAME),
                reply_markup=reply_markup,
                parse_mode=enums.ParseMode.HTML
            )
        return

    data = message.command[1].strip()
    logger.info(f"Start payload received for user {message.from_user.id if message.from_user else 'Unknown'}: {data}")

    # Force Subscription Check (/start with payload)
    if AUTH_CHANNEL and not await is_subscribed(client, message):
        try:
            invite_link = await client.create_chat_invite_link(int(AUTH_CHANNEL))
        except ChatAdminRequired:
            logger.error("Make sure bot is admin in the ForceSub channel!")
            return

        btn = [[InlineKeyboardButton("✇ Join Channel ✇", url=invite_link.invite_link)]]

        if data != "subscribe":
            try:
                kk, file_id = data.split("_", 1)
                pre = 'checksubp' if kk == 'filep' else 'checksub'
                btn.append([InlineKeyboardButton("↺ Try Again ↺", callback_data=f"{pre}#{file_id}")])
            except (IndexError, ValueError):
                btn.append([InlineKeyboardButton("↺ Try Again ↺", url=f"https://t.me/{bot_username}?start={data}")])

        await client.send_photo(
            chat_id=message.from_user.id,
            photo=FORCE_IMG,
            caption="<b><u>🔰PLEASE FOLLOW THIS RULES🔰</u></b>\n\n<i>Click the</i><b>☛ Join Channel ☚</b> <i>And then Click</i> <b>☛ Try Again ☚</b> <i>And you Will Get the file.🗳️</i>\n\n<i>താഴെ ഉള്ള ജോയിൻ ലിങ്കിൽ ക്ലിക്ക് ചെയ്തു</i> <b>☛ Join Channel ☚</b> <i>ക്ലിക്ക് ചെയ്ത് കഴിഞ്ഞ്</i> <b>☛ Try Again ☚</b> <i>ക്ലിക്ക് ചെയ്താൽ നിങ്ങൾക് സിനിമ ലഭിക്കുന്നതാണ്.🗳️</i>",
            reply_markup=InlineKeyboardMarkup(btn),
            parse_mode=enums.ParseMode.HTML
        )
        return

    if data in ["subscribe", "error", "okay", "help"]:
        grpid = await active_connection(str(message.from_user.id)) if message.from_user else None
        settings = await get_settings(int(grpid)) if grpid else None
        start_pic_enabled = settings.get("start_pic", True) if settings else True

        buttons = [
            [
                InlineKeyboardButton('+ Add Me To Group +', url=f'http://t.me/{bot_username}?startgroup=true')
            ],
            [
                InlineKeyboardButton('✘ Close', callback_data='close_data'),
                InlineKeyboardButton('About 〄', callback_data='about')
            ]
        ]
        reply_markup = InlineKeyboardMarkup(buttons)

        if start_pic_enabled:
            await message.reply_photo(
                photo=random.choice(PICS),
                caption=script.START_TXT.format(message.from_user.mention if message.from_user else "Friend", bot_username, temp.B_NAME),
                reply_markup=reply_markup,
                parse_mode=enums.ParseMode.HTML
            )
        else:
            await message.reply_text(
                text=script.START_TXT.format(message.from_user.mention if message.from_user else "Friend", bot_username, temp.B_NAME),
                reply_markup=reply_markup,
                parse_mode=enums.ParseMode.HTML
            )
        return

    # Handle Private Settings Panel Redirect from Group
    if data.startswith("settings_"):
        grp_id = int(data.split("_")[1])
        user_id = message.from_user.id
        try:
            member = await client.get_chat_member(grp_id, user_id)
            if not (member.status in [enums.ChatMemberStatus.OWNER, enums.ChatMemberStatus.ADMINISTRATOR] or user_id in ADMINS):
                return await message.reply("⚠️ You need to be an Admin of that group to change settings!")
        except Exception:
            return await message.reply("⚠️ Make sure I am present in that group and you are an admin!")

        settings = await get_settings(grp_id)
        title = "Group"
        try:
            chat = await client.get_chat(grp_id)
            if chat and chat.title:
                title = chat.title
        except Exception as err:
            logger.error(f"Error fetching chat title: {err}")

        if settings is not None:
            buttons = [
                [
                    InlineKeyboardButton('Button', callback_data=f'setgs#button#{settings.get("button", True)}#{grp_id}#1'),
                    InlineKeyboardButton('Single' if settings.get("button", True) else 'Double', callback_data=f'setgs#button#{settings.get("button", True)}#{grp_id}#1')
                ],
                [
                    InlineKeyboardButton('Bot PM', callback_data=f'setgs#botpm#{settings.get("botpm", True)}#{grp_id}#1'),
                    InlineKeyboardButton('√ Yes' if settings.get("botpm", True) else '❌ No', callback_data=f'setgs#botpm#{settings.get("botpm", True)}#{grp_id}#1')
                ],
                [
                    InlineKeyboardButton('File Secure', callback_data=f'setgs#file_secure#{settings.get("file_secure", False)}#{grp_id}#1'),
                    InlineKeyboardButton('√ Yes' if settings.get("file_secure", False) else '❌ No', callback_data=f'setgs#file_secure#{settings.get("file_secure", False)}#{grp_id}#1')
                ],
                [
                    InlineKeyboardButton('IMDB', callback_data=f'setgs#imdb#{settings.get("imdb", True)}#{grp_id}#1'),
                    InlineKeyboardButton('√ Yes' if settings.get("imdb", True) else '❌ No', callback_data=f'setgs#imdb#{settings.get("imdb", True)}#{grp_id}#1')
                ],
                [
                    InlineKeyboardButton('Spell Msg', callback_data=f'setgs#spell_check#{settings.get("spell_check", True)}#{grp_id}#1'),
                    InlineKeyboardButton('√ Yes' if settings.get("spell_check", True) else '❌ No', callback_data=f'setgs#spell_check#{settings.get("spell_check", True)}#{grp_id}#1')
                ],
                [
                    InlineKeyboardButton('Close', callback_data='close_data'),
                    InlineKeyboardButton('Next ⇛', callback_data=f'set_group_menu#{grp_id}#2')
                ]
            ]
            reply_markup = InlineKeyboardMarkup(buttons)
            await message.reply_text(
                text=f"<b>⚙️ Private Settings Panel for {title} (Page 1/2)</b>",
                reply_markup=reply_markup,
                parse_mode=enums.ParseMode.HTML
            )
        return

    # Handle Direct Channel Deep Link Search
    if data.startswith("search_"):
        search_query = data.split("search_", 1)[1].replace("_", " ")
        message.text = search_query
        await auto_filter(client, message)
        return

    # Handle Standard Deep Link Search
    if "_" not in data and not data.startswith("BATCH") and not data.startswith("DSTORE"):
        search_query = data.replace("_", " ")
        message.text = search_query
        await auto_filter(client, message)
        return

    user = message.from_user
    user_mention = user.mention if user else "Friend"
    user_name = user.first_name if user else "User"

    if data.split("-", 1)[0] == "BATCH":
        sts = await message.reply("⏳ Please wait, processing batch files...")
        batch_file_id = data.split("-", 1)[1]
        msgs = BATCH_FILES.get(batch_file_id)
        if not msgs:
            file = await client.download_media(batch_file_id)
            try:
                with open(file, 'r', encoding='utf-8') as file_data:
                    msgs = json.loads(file_data.read())
            except Exception:
                await sts.edit("❌ Failed to process batch file!")
                return await client.send_message(LOG_CHANNEL, "⚠️ UNABLE TO OPEN BATCH FILE.")
            os.remove(file)
            BATCH_FILES[batch_file_id] = msgs

        for msg in msgs:
            title = msg.get("title")
            size = get_size(int(msg.get("size", 0)))
            f_caption = _build_file_caption(title, size, msg.get("caption", ""), user_mention, user_name)
            try:
                await client.send_cached_media(
                    chat_id=message.from_user.id,
                    file_id=msg.get("file_id"),
                    caption=f_caption,
                    protect_content=msg.get('protect', False),
                    parse_mode=enums.ParseMode.HTML
                )
            except FloodWait as e:
                await asyncio.sleep(_flood_wait_seconds(e))
                await client.send_cached_media(
                    chat_id=message.from_user.id,
                    file_id=msg.get("file_id"),
                    caption=f_caption,
                    protect_content=msg.get('protect', False),
                    parse_mode=enums.ParseMode.HTML
                )
            except Exception as err:
                logger.warning(err, exc_info=True)
                continue
            await asyncio.sleep(1)
        await sts.delete()
        return

    elif data.split("-", 1)[0] == "DSTORE":
        sts = await message.reply("⏳ Please wait, processing stored batch...")
        b_string = data.split("-", 1)[1]
        decoded = (base64.urlsafe_b64decode(b_string + "=" * (-len(b_string) % 4))).decode("ascii")
        try:
            f_msg_id, l_msg_id, f_chat_id, protect = decoded.split("_", 3)
        except Exception:
            f_msg_id, l_msg_id, f_chat_id = decoded.split("_", 2)
            protect = "/pbatch" if PROTECT_CONTENT else "batch"

        async for msg in client.iter_messages(int(f_chat_id), int(l_msg_id), int(f_msg_id)):
            if msg.media:
                media = getattr(msg, msg.media.value)
                title = getattr(media, 'file_name', '')
                size = get_size(getattr(media, 'file_size', 0))
                orig_caption = getattr(msg, 'caption', '') or ''
                f_caption = _build_file_caption(title, size, orig_caption, user_mention, user_name)
                try:
                    await msg.copy(message.chat.id, caption=f_caption, protect_content=True if protect == "/pbatch" else False, parse_mode=enums.ParseMode.HTML)
                except FloodWait as e:
                    await asyncio.sleep(_flood_wait_seconds(e))
                    await msg.copy(message.chat.id, caption=f_caption, protect_content=True if protect == "/pbatch" else False, parse_mode=enums.ParseMode.HTML)
                except Exception as err:
                    logger.exception(err)
                    continue
            elif msg.empty:
                continue
            else:
                try:
                    await msg.copy(message.chat.id, protect_content=True if protect == "/pbatch" else False)
                except FloodWait as e:
                    await asyncio.sleep(_flood_wait_seconds(e))
                    await msg.copy(message.chat.id, protect_content=True if protect == "/pbatch" else False)
                except Exception as err:
                    logger.exception(err)
                    continue
            await asyncio.sleep(1)
        return await sts.delete()

    # Single File Delivery (handles `file_<id>` and `filep_<id>`)
    if "_" in data:
        pre, file_id = data.split("_", 1)
    else:
        pre, file_id = "", data

    logger.info(f"Fetching file details for pre='{pre}', file_id='{file_id}'")

    try:
        files_ = await get_file_details(file_id, user_id=message.from_user.id)
    except TypeError:
        files_ = await get_file_details(file_id)
    except Exception as err:
        logger.exception(f"Error in get_file_details for {file_id}: {err}")
        files_ = None

    if not files_:
        try:
            msg = await client.send_cached_media(
                chat_id=message.from_user.id,
                file_id=file_id,
                protect_content=True if pre == "filep" else False,
            )
            title = None
            size_str = None
            if getattr(msg, "media", None):
                media_obj = getattr(msg, msg.media.value, None)
                if media_obj:
                    title = getattr(media_obj, "file_name", None)
                    raw_size = getattr(media_obj, "file_size", None)
                    if raw_size:
                        size_str = get_size(int(raw_size))
            orig_cap = getattr(msg, "caption", None)
            f_caption = _build_file_caption(title, size_str, orig_cap, user_mention, user_name)
            file_keyboard = _build_file_keyboard(size_str)
            try:
                await msg.edit_caption(f_caption, reply_markup=file_keyboard, parse_mode=enums.ParseMode.HTML)
            except Exception as cap_err:
                logger.warning(f"Could not edit caption on fallback media: {cap_err}")
            logger.info(f"Delivered file via cached media fallback with caption: {file_id}")
            return
        except Exception as direct_err:
            logger.warning(f"Direct cached media fallback failed for '{file_id}': {direct_err}")

        try:
            padded = data + "=" * (-len(data) % 4)
            decoded_bytes = base64.urlsafe_b64decode(padded.encode("ascii"))
            decoded_str = decoded_bytes.decode("ascii")
            if "_" in decoded_str:
                b_pre, b_file_id = decoded_str.split("_", 1)
                msg = await client.send_cached_media(
                    chat_id=message.from_user.id,
                    file_id=b_file_id,
                    protect_content=True if b_pre == "filep" else False,
                )
                title = None
                size_str = None
                if getattr(msg, "media", None):
                    media_obj = getattr(msg, msg.media.value, None)
                    if media_obj:
                        title = getattr(media_obj, "file_name", None)
                        raw_size = getattr(media_obj, "file_size", None)
                        if raw_size:
                            size_str = get_size(int(raw_size))
                f_caption = _build_file_caption(title, size_str, getattr(msg, "caption", None), user_mention, user_name)
                try:
                    await msg.edit_caption(f_caption, reply_markup=_build_file_keyboard(size_str), parse_mode=enums.ParseMode.HTML)
                except Exception:
                    pass
                return
        except Exception:
            pass

        logger.error(f"No file found for payload '{data}'")
        return await message.reply('❌ No such file exists!')

    files = files_[0]
    title = getattr(files, "file_name", None)
    size_str = get_size(getattr(files, "file_size", 0))
    orig_caption = getattr(files, "caption", None)
    actual_file_id = getattr(files, "file_id", file_id)
    f_caption = _build_file_caption(title, size_str, orig_caption, user_mention, user_name)
    file_keyboard = _build_file_keyboard(size_str)

    try:
        await client.send_cached_media(
            chat_id=message.from_user.id,
            file_id=actual_file_id,
            caption=f_caption,
            reply_markup=file_keyboard,
            protect_content=True if pre == 'filep' else False,
            parse_mode=enums.ParseMode.HTML
        )
        logger.info(f"Successfully sent file {actual_file_id} to user {message.from_user.id}")
    except Exception as err:
        logger.exception(f"Error sending cached media in PM for {actual_file_id}: {err}")
        await message.reply("❌ Failed to send file! Please try again.")


# --------------------------------------------------------------------------- #
#  Clone Bot Callback Handler (Triggers clone.py guide from /start menu)       #
# --------------------------------------------------------------------------- #

@Client.on_callback_query(filters.regex(r"^clone_bot_start$"))
async def clone_bot_start_callback(client: Client, query):
    """
    Triggers the clone bot creation guide when the user clicks 'Create Clone Bot' in PM start menu.
    """
    await clone_bot_start_callback_impl(client, query)


async def clone_bot_start_callback_impl(client, query):
    text = (
        "<b>🤖 Create Your Own Custom Clone Bot!</b>\n\n"
        "With your own clone bot, you can host your movies and files under your own bot username, "
        "manage groups, and customize settings easily!\n\n"
        "<b>📌 How to Create:</b>\n"
        "1. Go to @BotFather on Telegram.\n"
        "2. Send /newbot and follow the steps to create a new bot.\n"
        "3. Copy the <b>HTTP API Token</b> provided by BotFather.\n"
        "4. Send the token here using the command:\n"
        "   <code>/clone [YOUR_BOT_TOKEN]</code>\n\n"
        "<i>Example:</i> <code>/clone 123456789:ABCdefGhIJKlmNoPQRsTUVwxyZ</code>"
    )
    buttons = InlineKeyboardMarkup([
        [InlineKeyboardButton("🔙 Back to Start", callback_data="start")],
        [InlineKeyboardButton("Close ✘", callback_data="close_data")]
    ])
    try:
        await query.message.edit_text(text, reply_markup=buttons, parse_mode=enums.ParseMode.HTML)
    except Exception:
        await query.message.reply(text, reply_markup=buttons, parse_mode=enums.ParseMode.HTML)
    await query.answer()


# --------------------------------------------------------------------------- #
#  /assign_db Command Handler (Admin Only - Manual Paid DB Assignment with Dual Support) #
# --------------------------------------------------------------------------- #

@Client.on_message(filters.command('assign_db') & filters.user(ADMINS))
async def assign_database_handler(client: Client, message):
    """
    Manually assigns a specific paid database slot (1-10) to a user's clone bot
    using User ID or Bot Username.
    """
    if len(message.command) < 3:
        return await message.reply(
            "<b>⚠️ Usage Error!</b>\n\n"
            "Please provide both the DB Number (1-10) and the User ID or Bot Username.\n"
            "<b>Example:</b> <code>/assign_db 1 MyMovieBot</code> (or User ID <code>123456789</code>)",
            parse_mode=enums.ParseMode.HTML
        )

    try:
        db_slot_num = int(message.command[1])
        if not (1 <= db_slot_num <= 10):
            return await message.reply("⚠️ Invalid DB Number! Please provide a number between 1 and 10.")
    except ValueError:
        return await message.reply("⚠️ Invalid DB Number! Please provide a valid number (1-10).")

    identifier = message.command[2].strip()

    target_user_id = None
    target_username = None

    if identifier.isdigit():
        target_user_id = int(identifier)
    else:
        target_username = identifier.lstrip('@')

    from info import (
        PAID_DB_1, PAID_DB_2, PAID_DB_3, PAID_DB_4, PAID_DB_5,
        PAID_DB_6, PAID_DB_7, PAID_DB_8, PAID_DB_9, PAID_DB_10
    )

    paid_pool = {
        1: ("PAID_DB_1", PAID_DB_1), 2: ("PAID_DB_2", PAID_DB_2),
        3: ("PAID_DB_3", PAID_DB_3), 4: ("PAID_DB_4", PAID_DB_4),
        5: ("PAID_DB_5", PAID_DB_5), 6: ("PAID_DB_6", PAID_DB_6),
        7: ("PAID_DB_7", PAID_DB_7), 8: ("PAID_DB_8", PAID_DB_8),
        9: ("PAID_DB_9", PAID_DB_9), 10: ("PAID_DB_10", PAID_DB_10)
    }

    slot_name, target_uri = paid_pool.get(db_slot_num, (None, None))
    if not target_uri:
        return await message.reply(f"❌ Paid Database {db_slot_num} URI is not configured in environment variables!")

    from database.ia_filterdb import db as main_db
    if main_db is None:
        return await message.reply("❌ Main database connection error! Cannot proceed with assignment.")

    mapping_col = main_db["user_db_mappings"]

    slot_existing = await mapping_col.find_one({"slot_name": slot_name})
    if slot_existing:
        return await message.reply(
            f"<b>⚠️ Slot <code>{slot_name}</code> is already occupied!</b>\n"
            f"Currently assigned to: <code>{slot_existing.get('identifier')}</code>",
            parse_mode=enums.ParseMode.HTML
        )

    query_filter = {"$or": []}
    if target_user_id:
        query_filter["$or"].append({"user_id": target_user_id})
    if target_username:
        query_filter["$or"].append({"username": target_username})

    user_existing = await mapping_col.find_one(query_filter) if query_filter["$or"] else None
    if user_existing:
        return await message.reply(
            f"<b>⚠️ Target <code>{identifier}</code> already has an assigned slot!</b>\n"
            f"Existing Slot: <code>{user_existing.get('slot_name')}</code>",
            parse_mode=enums.ParseMode.HTML
        )

    try:
        await mapping_col.update_one(
            {"slot_name": slot_name},
            {"$set": {
                "slot_name": slot_name,
                "db_uri": target_uri,
                "user_id": target_user_id,
                "username": target_username,
                "identifier": identifier
            }},
            upsert=True
        )

        await message.reply(
            f"<b>✅ Successfully Assigned Database!</b>\n\n"
            f"🎯 <b>Target:</b> <code>{identifier}</code>\n"
            f"📂 <b>Assigned Slot:</b> <code>{slot_name} (Paid DB {db_slot_num})</code>\n"
            f"🔗 <b>Status:</b> Dedicated database active!",
            parse_mode=enums.ParseMode.HTML
        )

        try:
            from plugins.clone import ACTIVE_CLONES
            target_key = target_user_id if target_user_id else identifier
            if target_key in ACTIVE_CLONES:
                clone_bot_client = ACTIVE_CLONES[target_key]
                notification_text = (
                    f"<b>🎉 Congratulations! Your Dedicated Database is Now Active!</b>\n\n"
                    f"📂 <b>Assigned Slot:</b> <code>{slot_name}</code>\n"
                    f"🚀 Your bot has been successfully connected to your exclusive storage database.\n"
                    f"📊 You can now use the /status command here to check your database storage and file counts!"
                )

                close_keyboard = InlineKeyboardMarkup([[InlineKeyboardButton("✘ Close", callback_data="close_data")]])
                await clone_bot_client.send_message(
                    chat_id=target_key,
                    text=notification_text,
                    reply_markup=close_keyboard,
                    parse_mode=enums.ParseMode.HTML
                )
        except Exception as err:
            logger.error(f"Failed to send clone bot notification: {err}")

    except Exception as err:
        logger.error(f"Error saving DB mapping: {err}")
        await message.reply(f"❌ Failed to assign database: {err}")


# --------------------------------------------------------------------------- #
#  /channel Command Handler (Admin Only - View Indexed Channels)              #
# --------------------------------------------------------------------------- #

@Client.on_message(filters.command('channel') & filters.user(ADMINS))
async def channel_info_handler(client: Client, message):
    """
    Lists all indexed channels or groups configured in the bot.
    """
    if isinstance(CHANNELS, (int, str)):
        channels = [CHANNELS]
    elif isinstance(CHANNELS, (list, tuple, set)):
        channels = list(CHANNELS)
    else:
        raise ValueError("Unexpected type of CHANNELS configuration.")

    text = '📑 <b>Indexed Channels / Groups:</b>\n'
    for channel in channels:
        chat = await client.get_chat(channel)
        if chat.username:
            text += f'\n• @{chat.username}'
        else:
            text += f'\n• {chat.title or chat.first_name}'

    text += f'\n\n<b>Total Indexed Sources:</b> {len(channels)}'

    if len(text) < 4096:
        await message.reply(text, parse_mode=enums.ParseMode.HTML)
    else:
        file_path = 'Indexed_Channels.txt'
        with open(file_path, 'w', encoding='utf-8') as f:
            f.write(text)
        await message.reply_document(file_path, caption="📁 <b>Indexed Channels List</b>", parse_mode=enums.ParseMode.HTML)
        os.remove(file_path)


# --------------------------------------------------------------------------- #
#  /logs Command Handler (Admin Only - Download Log File)                     #
# --------------------------------------------------------------------------- #

@Client.on_message(filters.command('logs') & filters.user(ADMINS))
async def log_file_handler(client: Client, message):
    """
    Sends the bot's system log file to administrators.
    """
    try:
        await message.reply_document('TelegramBot.log', caption="📋 <b>System Logs File</b>", parse_mode=enums.ParseMode.HTML)
    except Exception as err:
        await message.reply(f"❌ <b>Error reading log file:</b> <code>{err}</code>", parse_mode=enums.ParseMode.HTML)


# --------------------------------------------------------------------------- #
#  /delete Command Handler (Admin Only - Delete File from DB)                 #
# --------------------------------------------------------------------------- #

@Client.on_message(filters.command('delete') & filters.user(ADMINS))
async def delete_file_handler(client: Client, message):
    """
    Deletes a specific media file from the database in response to a replied message.
    """
    if Media is None:
        return await message.reply("❌ Database Media model is not initialized!", quote=True)

    reply = message.reply_to_message
    if reply and reply.media:
        status_msg = await message.reply("⏳ Processing deletion...", quote=True)
    else:
        return await message.reply("⚠️ Please reply to a media file with /delete to remove it from the database!", quote=True)

    for file_type in ("document", "video", "audio"):
        media = getattr(reply, file_type, None)
        if media is not None:
            break
    else:
        return await status_msg.edit("❌ This is not a supported file format!")

    file_id, _ = unpack_new_file_id(media.file_id)

    result = await Media.collection.delete_one({'_id': file_id})
    if result.deleted_count:
        await status_msg.edit("✅ File successfully deleted from database!")
    else:
        file_name = re.sub(r"(_|\-|\.|\+)", " ", str(media.file_name))
        result = await Media.collection.delete_many({
            'file_name': file_name,
            'file_size': media.file_size,
            'mime_type': media.mime_type
        })
        if result.deleted_count:
            await status_msg.edit("✅ File successfully deleted from database!")
        else:
            result = await Media.collection.delete_many({
                'file_name': media.file_name,
                'file_size': media.file_size,
                'mime_type': media.mime_type
            })
            if result.deleted_count:
                await status_msg.edit("✅ File successfully deleted from database!")
            else:
                await status_msg.edit("❌ File not found in database!")


# --------------------------------------------------------------------------- #
#  /deleteall Command Handler (Admin Only - Drop Database Index)              #
# --------------------------------------------------------------------------- #

@Client.on_message(filters.command('deleteall') & filters.user(ADMINS))
async def delete_all_index_handler(client: Client, message):
    """
    Prompts confirmation to drop all indexed files from the database collection.
    """
    await message.reply_text(
        '⚠️ <b>WARNING:</b> This will delete all indexed files from the database.\nDo you want to continue?',
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton(text="✅ Yes, Delete All", callback_data="autofilter_delete")],
            [InlineKeyboardButton(text="❌ Cancel", callback_data="close_data")],
        ]),
        quote=True,
        parse_mode=enums.ParseMode.HTML
    )


@Client.on_callback_query(filters.regex(r'^autofilter_delete'))
async def delete_all_index_confirm_handler(client: Client, query):
    """
    Executes dropping of the media collection after confirmation.
    """
    if Media is None:
        return await query.answer("Database Media model is not initialized!", show_alert=True)
    await Media.collection.drop()
    await query.answer('All indexed files have been successfully cleared!', show_alert=True)
    await query.message.edit('✅ Successfully deleted all indexed files from database.')


# --------------------------------------------------------------------------- #
#  /settings Command Handler (Group & Direct Private PM Full Menu)            #
# --------------------------------------------------------------------------- #

@Client.on_message(filters.command('settings') & (filters.group | filters.private))
async def settings_handler(client: Client, message):
    """
    Displays group or private settings panel for administrators.
    """
    userid = message.from_user.id if message.from_user else None
    if not userid:
        return

    chat_type = message.chat.type

    if chat_type in [enums.ChatType.GROUP, enums.ChatType.SUPERGROUP]:
        chat_id = message.chat.id
        try:
            member = await client.get_chat_member(chat_id, userid)
            is_admin = member.status in [enums.ChatMemberStatus.OWNER, enums.ChatMemberStatus.ADMINISTRATOR]
        except Exception:
            is_admin = False

        if not is_admin and userid not in ADMINS:
            warning_caption = (
                f"<b>👋 Hello {message.from_user.mention},\n\n"
                "❌ You do not have permission to use the <code>/settings</code> command!\n"
                "⚠️ Only group administrators are allowed to change these settings.</b>"
            )
            btn = [[InlineKeyboardButton("Delete 🗑️", callback_data="close_data")]]
            sent_msg = await message.reply_photo(
                photo=SET_IMG,
                caption=warning_caption,
                reply_markup=InlineKeyboardMarkup(btn)
            )
            await asyncio.sleep(4)
            try:
                await sent_msg.delete()
                await message.delete()
            except Exception:
                pass
            return

        bot_username = await _resolve_bot_username(client)
        buttons = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("•Open(Group)", callback_data=f"set_group_menu#{chat_id}#1"),
                InlineKeyboardButton("Private(PM)•", url=f"https://t.me/{bot_username}?start=settings_{chat_id}")
            ],
            [
                InlineKeyboardButton("✗ Close Msg ✗", callback_data="close_data")
            ]
        ])

        await message.reply_text(
            "<b>⚙️ Bot Settings Panel</b>\n\nChoose how you want to manage your settings:",
            reply_markup=buttons,
            quote=True,
            reply_to_message_id=message.id
        )
        return

    elif chat_type == enums.ChatType.PRIVATE:
        grpid = await active_connection(str(userid))
        title = "Group"
        if grpid is not None:
            grp_id = grpid
            try:
                chat = await client.get_chat(grp_id)
                if chat and chat.title:
                    title = chat.title
                member = await client.get_chat_member(grp_id, userid)
                is_admin = member.status in [enums.ChatMemberStatus.OWNER, enums.ChatMemberStatus.ADMINISTRATOR]
            except Exception:
                is_admin = False

            if not is_admin and userid not in ADMINS:
                return await message.reply("⚠️ You do not have permission to manage this group's settings!")

            settings = await get_settings(grp_id)
            if settings is not None:
                buttons = [
                    [
                        InlineKeyboardButton('⊶Button⊶', callback_data=f'setgs#button#{settings.get("button", True)}#{grp_id}#1'),
                        InlineKeyboardButton('Single' if settings.get("button", True) else 'Double', callback_data=f'setgs#button#{settings.get("button", True)}#{grp_id}#1')
                    ],
                    [
                        InlineKeyboardButton('⊶Bot PM⊶', callback_data=f'setgs#botpm#{settings.get("botpm", True)}#{grp_id}#1'),
                        InlineKeyboardButton('√ Yes' if settings.get("botpm", True) else '⛌ No', callback_data=f'setgs#botpm#{settings.get("botpm", True)}#{grp_id}#1')
                    ],
                    [
                        InlineKeyboardButton('⊶File Secure⊶', callback_data=f'setgs#file_secure#{settings.get("file_secure", False)}#{grp_id}#1'),
                        InlineKeyboardButton('√ Yes' if settings.get("file_secure", False) else '⛌ No', callback_data=f'setgs#file_secure#{settings.get("file_secure", False)}#{grp_id}#1')
                    ],
                    [
                        InlineKeyboardButton('⊶IMDB⊶', callback_data=f'setgs#imdb#{settings.get("imdb", True)}#{grp_id}#1'),
                        InlineKeyboardButton('√ Yes' if settings.get("imdb", True) else '⛌ No', callback_data=f'setgs#imdb#{settings.get("imdb", True)}#{grp_id}#1')
                    ],
                    [
                        InlineKeyboardButton('⊶Spell Msg⊶', callback_data=f'setgs#spell_check#{settings.get("spell_check", True)}#{grp_id}#1'),
                        InlineKeyboardButton('√ Yes' if settings.get("spell_check", True) else '⛌ No', callback_data=f'setgs#spell_check#{settings.get("spell_check", True)}#{grp_id}#1')
                    ],
                    [
                        InlineKeyboardButton('✗ Close', callback_data='close_data'),
                        InlineKeyboardButton('Next ⇛', callback_data=f'set_group_menu#{grp_id}#2')
                    ]
                ]
                reply_markup = InlineKeyboardMarkup(buttons)
                await message.reply_text(
                    text=f"<b>⚙️ Private Settings Panel for {title} (Page 1/2)</b>",
                    reply_markup=reply_markup,
                    parse_mode=enums.ParseMode.HTML
                )
            return
        else:
            await message.reply("⚠️ Please connect to any group first using /connect to manage group settings!")
            return


# --------------------------------------------------------------------------- #
#  Group & PM Settings Menu Pagination & Update Handlers                      #
# --------------------------------------------------------------------------- #

@Client.on_callback_query(filters.regex(r"^set_group_menu#"))
async def set_group_menu_callback_handler(client: Client, query):
    """
    Handles pagination for group settings panels (Page 1 and Page 2).
    """
    data_parts = query.data.split("#")
    grp_id_raw = data_parts[1]
    page = int(data_parts[2]) if len(data_parts) > 2 else 1

    user_id = query.from_user.id
    try:
        grp_id = int(grp_id_raw)
    except ValueError:
        grp_id = grp_id_raw

    if isinstance(grp_id, int):
        try:
            member = await client.get_chat_member(grp_id, user_id)
            if not (member.status in [enums.ChatMemberStatus.OWNER, enums.ChatMemberStatus.ADMINISTRATOR] or user_id in ADMINS):
                return await query.answer("⚠️ You need to be an Admin to change settings!", show_alert=True)
        except Exception:
            pass

    settings = await get_settings(grp_id)
    title = "Group"
    if isinstance(grp_id, int):
        try:
            chat = await client.get_chat(grp_id)
            if chat and chat.title:
                title = chat.title
        except Exception as err:
            logger.error(f"Error fetching chat title: {err}")

    if settings is not None:
        if page == 1:
            buttons = [
                [
                    InlineKeyboardButton('⊶Button⊶', callback_data=f'setgs#button#{settings.get("button", True)}#{grp_id}#1'),
                    InlineKeyboardButton('Single' if settings.get("button", True) else 'Double', callback_data=f'setgs#button#{settings.get("button", True)}#{grp_id}#1')
                ],
                [
                    InlineKeyboardButton('⊶Bot PM⊶', callback_data=f'setgs#botpm#{settings.get("botpm", True)}#{grp_id}#1'),
                    InlineKeyboardButton('√ Yes' if settings.get("botpm", True) else '⛌ No', callback_data=f'setgs#botpm#{settings.get("botpm", True)}#{grp_id}#1')
                ],
                [
                    InlineKeyboardButton('⊶File Secure⊶', callback_data=f'setgs#file_secure#{settings.get("file_secure", False)}#{grp_id}#1'),
                    InlineKeyboardButton('√ Yes' if settings.get("file_secure", False) else '⛌ No', callback_data=f'setgs#file_secure#{settings.get("file_secure", False)}#{grp_id}#1')
                ],
                [
                    InlineKeyboardButton('⊶IMDB⊶', callback_data=f'setgs#imdb#{settings.get("imdb", True)}#{grp_id}#1'),
                    InlineKeyboardButton('√ Yes' if settings.get("imdb", True) else '⛌ No', callback_data=f'setgs#imdb#{settings.get("imdb", True)}#{grp_id}#1')
                ],
                [
                    InlineKeyboardButton('⊶Spell Msg⊶', callback_data=f'setgs#spell_check#{settings.get("spell_check", True)}#{grp_id}#1'),
                    InlineKeyboardButton('√ Yes' if settings.get("spell_check", True) else '⛌ No', callback_data=f'setgs#spell_check#{settings.get("spell_check", True)}#{grp_id}#1')
                ],
                [
                    InlineKeyboardButton('✗ Close', callback_data='close_data'),
                    InlineKeyboardButton('Next ⇛', callback_data=f'set_group_menu#{grp_id}#2')
                ]
            ]
            text = f"<b>⚙️ Settings for {title} (Page 1/2)</b>"
        else:
            antilink = settings.get("antilink", False)
            start_pic = settings.get("start_pic", True)
            buttons = [
                [
                    InlineKeyboardButton('⊶Welcome⊶', callback_data=f'setgs#welcome#{settings.get("welcome", True)}#{grp_id}#2'),
                    InlineKeyboardButton('√ Yes' if settings.get("welcome", True) else '⛌ No', callback_data=f'setgs#welcome#{settings.get("welcome", True)}#{grp_id}#2')
                ],
                [
                    InlineKeyboardButton('⊶Goodbye⊶', callback_data=f'setgs#goodbye#{settings.get("goodbye", False)}#{grp_id}#2'),
                    InlineKeyboardButton('√ Yes' if settings.get("goodbye", False) else '⛌ No', callback_data=f'setgs#goodbye#{settings.get("goodbye", False)}#{grp_id}#2')
                ],
                [
                    InlineKeyboardButton('⊶Force Sub⊶', callback_data=f'setgs#forcesub#{settings.get("forcesub", True)}#{grp_id}#2'),
                    InlineKeyboardButton('√ Yes' if settings.get("forcesub", True) else '⛌ No', callback_data=f'setgs#forcesub#{settings.get("forcesub", True)}#{grp_id}#2')
                ],
                [
                    InlineKeyboardButton('⊶Anti-Link⊶', callback_data=f'setgs#antilink#{antilink}#{grp_id}#2'),
                    InlineKeyboardButton('√ On' if antilink else '⛌ Off', callback_data=f'setgs#antilink#{antilink}#{grp_id}#2')
                ],
                [
                    InlineKeyboardButton('⊶Start Img⊶', callback_data=f'setgs#start_pic#{start_pic}#{grp_id}#2'),
                    InlineKeyboardButton('√ On' if start_pic else '⛌ Off', callback_data=f'setgs#start_pic#{start_pic}#{grp_id}#2')
                ],
                [
                    InlineKeyboardButton('⭅ Back', callback_data=f'set_group_menu#{grp_id}#1'),
                    InlineKeyboardButton('Close ✗', callback_data='close_data')
                ]
            ]
            text = f"<b>⚙️ Settings for {title} (Page 2/2)</b>"

        try:
            await query.message.edit_text(text, reply_markup=InlineKeyboardMarkup(buttons))
        except MessageNotModified:
            pass
    await query.answer()


@Client.on_callback_query(filters.regex(r"^setgs"))
async def settings_update_callback_handler(client: Client, query):
    """
    Updates individual group settings when toggled via inline buttons.
    """
    data_parts = query.data.split("#")
    _, set_type, status, grp_id_raw, page_str = data_parts[0], data_parts[1], data_parts[2], data_parts[3], data_parts[4] if len(data_parts) > 4 else "1"
    page_num = int(page_str)

    user_id = query.from_user.id
    try:
        grp_id = int(grp_id_raw)
    except ValueError:
        grp_id = grp_id_raw

    if isinstance(grp_id, int):
        try:
            member = await client.get_chat_member(grp_id, user_id)
            if not (member.status in [enums.ChatMemberStatus.OWNER, enums.ChatMemberStatus.ADMINISTRATOR] or user_id in ADMINS):
                return await query.answer("⚠️ You need to be an Admin to change settings!", show_alert=True)
        except Exception:
            pass

    new_status = False if status == "True" else True
    await save_group_settings(grp_id, set_type, new_status)

    settings = await get_settings(grp_id)
    title = "Group"
    if isinstance(grp_id, int):
        try:
            chat = await client.get_chat(grp_id)
            if chat and chat.title:
                title = chat.title
        except Exception as err:
            logger.error(f"Error fetching chat title: {err}")

    if settings is not None:
        if page_num == 1:
            buttons = [
                [
                    InlineKeyboardButton('⊶Button⊶', callback_data=f'setgs#button#{settings.get("button", True)}#{grp_id}#1'),
                    InlineKeyboardButton('Single' if settings.get("button", True) else 'Double', callback_data=f'setgs#button#{settings.get("button", True)}#{grp_id}#1')
                ],
                [
                    InlineKeyboardButton('⊶Bot PM⊶', callback_data=f'setgs#botpm#{settings.get("botpm", True)}#{grp_id}#1'),
                    InlineKeyboardButton('√ Yes' if settings.get("botpm", True) else '⛌ No', callback_data=f'setgs#botpm#{settings.get("botpm", True)}#{grp_id}#1')
                ],
                [
                    InlineKeyboardButton('⊶File Secure⊶', callback_data=f'setgs#file_secure#{settings.get("file_secure", False)}#{grp_id}#1'),
                    InlineKeyboardButton('√ Yes' if settings.get("file_secure", False) else '⛌ No', callback_data=f'setgs#file_secure#{settings.get("file_secure", False)}#{grp_id}#1')
                ],
                [
                    InlineKeyboardButton('⊶IMDB⊶', callback_data=f'setgs#imdb#{settings.get("imdb", True)}#{grp_id}#1'),
                    InlineKeyboardButton('√ Yes' if settings.get("imdb", True) else '⛌ No', callback_data=f'setgs#imdb#{settings.get("imdb", True)}#{grp_id}#1')
                ],
                [
                    InlineKeyboardButton('⊶Spell Msg⊶', callback_data=f'setgs#spell_check#{settings.get("spell_check", True)}#{grp_id}#1'),
                    InlineKeyboardButton('√ Yes' if settings.get("spell_check", True) else '⛌ No', callback_data=f'setgs#spell_check#{settings.get("spell_check", True)}#{grp_id}#1')
                ],
                [
                    InlineKeyboardButton('✗ Close', callback_data='close_data'),
                    InlineKeyboardButton('Next ⇛', callback_data=f'set_group_menu#{grp_id}#2')
                ]
            ]
            text = f"<b>⚙️ Settings for {title} (Page 1/2)</b>"
        else:
            antilink = settings.get("antilink", False)
            start_pic = settings.get("start_pic", True)
            buttons = [
                [
                    InlineKeyboardButton('⊶Welcome⊶', callback_data=f'setgs#welcome#{settings.get("welcome", True)}#{grp_id}#2'),
                    InlineKeyboardButton('√ Yes' if settings.get("welcome", True) else '⛌ No', callback_data=f'setgs#welcome#{settings.get("welcome", True)}#{grp_id}#2')
                ],
                [
                    InlineKeyboardButton('⊶Goodbye⊶', callback_data=f'setgs#goodbye#{settings.get("goodbye", False)}#{grp_id}#2'),
                    InlineKeyboardButton('√ Yes' if settings.get("goodbye", False) else '⛌ No', callback_data=f'setgs#goodbye#{settings.get("goodbye", False)}#{grp_id}#2')
                ],
                [
                    InlineKeyboardButton('⊶Force Sub⊶', callback_data=f'setgs#forcesub#{settings.get("forcesub", True)}#{grp_id}#2'),
                    InlineKeyboardButton('√ Yes' if settings.get("forcesub", True) else '⛌ No', callback_data=f'setgs#forcesub#{settings.get("forcesub", True)}#{grp_id}#2')
                ],
                [
                    InlineKeyboardButton('⊶Anti-Link⊶', callback_data=f'setgs#antilink#{antilink}#{grp_id}#2'),
                    InlineKeyboardButton('√ On' if antilink else '⛌ Off', callback_data=f'setgs#antilink#{antilink}#{grp_id}#2')
                ],
                [
                    InlineKeyboardButton('⊶Start Img⊶', callback_data=f'setgs#start_pic#{start_pic}#{grp_id}#2'),
                    InlineKeyboardButton('√ On' if start_pic else '⛌ Off', callback_data=f'setgs#start_pic#{start_pic}#{grp_id}#2')
                ],
                [
                    InlineKeyboardButton('⭅ Back', callback_data=f'set_group_menu#{grp_id}#1'),
                    InlineKeyboardButton('Close ✗', callback_data='close_data')
                ]
            ]
            text = f"<b>⚙️ Settings for {title} (Page 2/2)</b>"

        reply_markup = InlineKeyboardMarkup(buttons)
        try:
            await query.message.edit_text(text, reply_markup=reply_markup)
        except MessageNotModified:
            pass
    await query.answer('✅ Settings updated successfully!')


# --------------------------------------------------------------------------- #
#  /set_template Command Handler (Set Custom IMDB Template for Group)         #
# --------------------------------------------------------------------------- #

@Client.on_message(filters.command('set_template'))
async def save_template_handler(client: Client, message):
    """
    Updates the custom IMDB template configuration for the current group.
    """
    sts = await message.reply("⏳ Checking template...")
    userid = message.from_user.id if message.from_user else None
    if not userid:
        return await message.reply("⚠️ Anonymous admins cannot use this command directly. Use /connect in PM.")

    chat_type = message.chat.type

    if chat_type == enums.ChatType.PRIVATE:
        grpid = await active_connection(str(userid))
        if grpid is not None:
            grp_id = grpid
            try:
                chat = await client.get_chat(grpid)
                title = chat.title
            except Exception:
                return await message.reply_text("⚠️ Make sure I am present in your connected group!", quote=True)
        else:
            return await message.reply_text("⚠️ I am not connected to any groups!", quote=True)

    elif chat_type in [enums.ChatType.GROUP, enums.ChatType.SUPERGROUP]:
        grp_id = message.chat.id
        title = message.chat.title
    else:
        return

    st = await client.get_chat_member(grp_id, userid)
    if st.status not in [enums.ChatMemberStatus.ADMINISTRATOR, enums.ChatMemberStatus.OWNER] and str(userid) not in ADMINS:
        return await message.reply("⚠️ You need to be an administrator to change the template!")

    if len(message.command) < 2:
        return await sts.edit("❌ No template text provided!\n📌 <i>Usage:</i> <code>/set_template Your custom template text here</code>", parse_mode=enums.ParseMode.HTML)

    template = message.text.split(" ", 1)[1]
    await save_group_settings(grp_id, 'template', template)
    await sts.edit(f"✅ Successfully updated IMDB template for <b>{title}</b>:\n\n<code>{template}</code>", parse_mode=enums.ParseMode.HTML)
