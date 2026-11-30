"""
Core Channel Media Indexing Module
Automatically captures incoming documents, videos, and audio files from
configured source channels and securely indexes them into the database.
"""

import logging
from pyrogram import Client, filters
from pyrogram.types import Message
from info import CHANNELS
from database.ia_filterdb import save_file

logger = logging.getLogger(__name__)

# Media filter supporting documents, videos, and audio files
MEDIA_TYPES_FILTER = filters.document | filters.video | filters.audio


def _normalize_channels(raw_channels):
    """Normalizes CHANNELS config into a list of valid chat IDs or usernames."""
    if not raw_channels:
        return []
    if isinstance(raw_channels, (int, str)):
        return [raw_channels]
    if isinstance(raw_channels, (list, tuple, set)):
        return list(raw_channels)
    return []


TARGET_CHANNELS = _normalize_channels(CHANNELS)


@Client.on_message(filters.chat(TARGET_CHANNELS) & MEDIA_TYPES_FILTER)
async def incoming_channel_media_handler(client: Client, message: Message):
    """
    Listens to designated source channels, extracts media payloads,
    and indexes them into the database for auto-filtering.
    """
    target_media = None
    detected_media_type = None

    # Extract supported media object in priority order
    for media_category in ("document", "video", "audio"):
        media_object = getattr(message, media_category, None)
        if media_object is not None:
            target_media = media_object
            detected_media_type = media_category
            break

    if not target_media:
        return

    try:
        # Attach type and caption metadata expected by save_file
        try:
            target_media.file_type = detected_media_type
            target_media.caption = message.caption
        except Exception as attr_err:
            logger.warning(f"Could not set extra attributes directly on media object: {attr_err}")

        saved, status_code = await save_file(target_media)
        if saved:
            logger.info(f"Indexed {detected_media_type} from channel {message.chat.id} (msg_id={message.id})")
        elif status_code == 0:
            logger.debug(f"Duplicate media skipped from channel {message.chat.id} (msg_id={message.id})")
        else:
            logger.warning(f"File not saved from channel {message.chat.id} (status_code={status_code})")

    except Exception as err:
        logger.error(
            f"Failed to index incoming media file from channel {message.chat.id}: {err}",
            exc_info=True,
        )
