"""NapCat adapter for standalone QQ analysis."""

from __future__ import annotations

import asyncio
import base64
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from napcat import NapCatClient
from napcat.types.messages import Image, Reply, Text

from ..core.log import logger
from ..core.message_types import MessageContent, MessageContentType, UnifiedMessage


class NapCatQQAdapter:
    """Thin adapter around NapCat typed APIs and OneBot extension actions."""

    def __init__(self, client: NapCatClient, bot_self_ids: list[str] | None = None):
        self.client = client
        self.bot_self_ids = {str(item) for item in (bot_self_ids or [])}

    async def fetch_messages(
        self,
        group_id: str,
        days: int = 1,
        max_count: int = 1000,
        before_id: str | None = None,
    ) -> list[UnifiedMessage]:
        """Fetch group history using paginated get_group_msg_history calls."""
        chunk_size = 100
        raw_messages: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        end_time = datetime.now()
        start_timestamp = int((end_time - timedelta(days=days)).timestamp())
        current_anchor_id = before_id

        logger.info(
            "Fetching group history for %s (days=%s max_count=%s)",
            group_id,
            days,
            max_count,
        )

        while len(raw_messages) < max_count:
            fetch_count = min(chunk_size, max_count - len(raw_messages))
            params: dict[str, Any] = {
                "group_id": str(group_id),
                "count": fetch_count,
                "reverseOrder": True,
            }
            if current_anchor_id:
                params["message_seq"] = str(current_anchor_id)

            response = await self.client.get_group_msg_history(**params)
            messages = response.get("messages", [])
            if not messages:
                break

            first_message = messages[0]
            last_message = messages[-1]
            earliest = (
                first_message
                if first_message.get("time", 0) <= last_message.get("time", 0)
                else last_message
            )
            earliest_time = int(earliest.get("time", 0))

            for raw_message in messages:
                message_id = str(raw_message.get("message_id", ""))
                if not message_id or message_id in seen_ids:
                    continue

                sender_id = str(raw_message.get("sender", {}).get("user_id", ""))
                if sender_id in self.bot_self_ids:
                    continue

                timestamp = int(raw_message.get("time", 0))
                if start_timestamp <= timestamp <= int(end_time.timestamp()):
                    raw_messages.append(raw_message)
                    seen_ids.add(message_id)

            new_anchor_id = (
                earliest.get("message_seq")
                or earliest.get("real_id")
                or earliest.get("seq")
                or earliest.get("message_id")
            )
            if earliest_time < start_timestamp:
                break
            if current_anchor_id and str(new_anchor_id) == str(current_anchor_id):
                break

            current_anchor_id = str(new_anchor_id)
            await asyncio.sleep(0.05)

        unified_messages = [
            message
            for raw_message in raw_messages
            if (message := self._convert_message(raw_message, str(group_id))) is not None
        ]
        unified_messages.sort(key=lambda item: item.timestamp)
        logger.info(
            "Fetched %s usable messages for group %s",
            len(unified_messages),
            group_id,
        )
        return unified_messages

    async def send_text(
        self,
        group_id: str,
        text: str,
        reply_to: str | None = None,
    ) -> int:
        """Send a text report to a group."""
        if reply_to:
            response = await self.client.send_group_msg(
                group_id=str(group_id),
                message=[Reply(id=str(reply_to)), Text(text=text)],
            )
            return int(response["message_id"])

        response = await self.client.send_group_msg(group_id=str(group_id), message=text)
        return int(response["message_id"])

    async def send_image(
        self,
        group_id: str,
        image_path: str,
        caption: str = "",
        reply_to: str | None = None,
    ) -> int:
        """Send an image report to a group."""
        file_uri = image_path
        if not file_uri.startswith(("http://", "https://", "base64://", "file://")):
            file_uri = Path(image_path).resolve().as_uri()

        message: list[Any] = []
        if reply_to:
            message.append(Reply(id=str(reply_to)))
        if caption:
            message.append(Text(text=caption))
        message.append(Image(file=file_uri))

        response = await self.client.send_group_msg(group_id=str(group_id), message=message)
        return int(response["message_id"])

    async def send_file(
        self,
        group_id: str,
        file_path: str,
        filename: str | None = None,
        folder_id: str | None = None,
    ) -> bool:
        """Upload a file to the group file area."""
        return await self.upload_group_file_to_folder(
            group_id=group_id,
            file_path=file_path,
            filename=filename,
            folder_id=folder_id,
        )

    async def get_group_name(self, group_id: str) -> str:
        """Resolve a group name if the API can provide it."""
        try:
            response = await self.client.get_group_info(group_id=str(group_id))
        except Exception:
            logger.debug("Failed to fetch group info for %s", group_id, exc_info=True)
            return group_id
        return str(response.get("group_name") or group_id)

    async def get_group_ids(self) -> list[str]:
        """List group IDs visible to the bot."""
        try:
            response = await self.client.get_group_list()
        except Exception:
            logger.debug("Failed to fetch group list", exc_info=True)
            return []
        return [
            str(group.get("group_id", ""))
            for group in response or []
            if str(group.get("group_id", "")).strip()
        ]

    async def upload_group_file_to_folder(
        self,
        group_id: str,
        file_path: str,
        filename: str | None = None,
        folder_id: str | None = None,
    ) -> bool:
        """Upload a file to a specific group-file folder."""
        params: dict[str, Any] = {
            "group_id": str(group_id),
            "file": str(file_path),
            "name": filename or image_safe_name(file_path),
        }
        if folder_id:
            params["folder"] = str(folder_id)

        try:
            await self._call_action("upload_group_file", **params)
            logger.info(
                "Group file uploaded: %s -> %s%s",
                params["name"],
                group_id,
                f" (folder={folder_id})" if folder_id else "",
            )
            return True
        except Exception as exc:
            logger.warning(
                "Path-based group file upload failed for %s (%s), falling back to base64",
                params["name"],
                exc,
            )

        file_b64 = await self._get_base64_from_file(file_path)
        if not file_b64:
            logger.error("Unable to base64-encode file for upload: %s", file_path)
            return False

        params["file"] = file_b64
        try:
            await self._call_action("upload_group_file", **params)
            logger.info("Group file uploaded via base64: %s -> %s", params["name"], group_id)
            return True
        except Exception:
            logger.exception("Group file upload failed for %s", file_path)
            return False

    async def create_group_file_folder(
        self,
        group_id: str,
        folder_name: str,
    ) -> str | None:
        """Create a folder under the group-file root directory."""
        try:
            result = await self._call_action(
                "create_group_file_folder",
                group_id=str(group_id),
                name=folder_name,
                parent_id="/",
            )
        except Exception as exc:
            error_msg = str(exc).lower()
            if "exist" in error_msg or "已存在" in error_msg:
                logger.info("Group file folder already exists: %s (%s)", folder_name, group_id)
                return None
            logger.warning("Failed to create group file folder %s (%s): %s", folder_name, group_id, exc)
            return None

        if isinstance(result, dict):
            folder_id = result.get("folder_id") or result.get("id")
            if folder_id:
                return str(folder_id)
        return None

    async def get_group_file_root_folders(self, group_id: str) -> list[dict[str, Any]]:
        """Fetch root folders from the group-file area."""
        try:
            result = await self._call_action("get_group_root_files", group_id=str(group_id))
        except Exception:
            logger.debug("Failed to fetch group file folders for %s", group_id, exc_info=True)
            return []

        if isinstance(result, dict):
            folders = result.get("folders", [])
            if isinstance(folders, list):
                return [folder for folder in folders if isinstance(folder, dict)]
        return []

    async def find_or_create_folder(self, group_id: str, folder_name: str) -> str | None:
        """Find a root folder by name, creating it if necessary."""
        if not folder_name.strip():
            return None

        folders = await self.get_group_file_root_folders(group_id)
        for folder in folders:
            name = folder.get("folder_name") or folder.get("name") or ""
            folder_id = folder.get("folder_id") or folder.get("id") or ""
            if str(name).strip() == folder_name and folder_id:
                return str(folder_id)

        created_id = await self.create_group_file_folder(group_id, folder_name)
        if created_id:
            return created_id

        folders = await self.get_group_file_root_folders(group_id)
        for folder in folders:
            name = folder.get("folder_name") or folder.get("name") or ""
            folder_id = folder.get("folder_id") or folder.get("id") or ""
            if str(name).strip() == folder_name and folder_id:
                return str(folder_id)

        logger.warning("Unable to resolve group file folder %s for %s", folder_name, group_id)
        return None

    async def upload_group_album(
        self,
        group_id: str,
        image_path: str,
        album_id: str | None = None,
        album_name: str | None = None,
    ) -> bool:
        """Upload an image into a group album using supported NapCat actions."""
        resolved_album_id = album_id
        if not resolved_album_id:
            albums = await self.get_group_album_list(group_id)
            if albums:
                resolved_album_id = str(
                    albums[0].get("album_id") or albums[0].get("id") or ""
                ).strip()

        if not resolved_album_id:
            logger.info("No target album available for group %s; skipping album upload", group_id)
            return False

        path_params = {
            "group_id": str(group_id),
            "file": str(image_path),
            "album_id": str(resolved_album_id),
        }
        if album_name:
            path_params["album_name"] = album_name

        for action in ("upload_image_to_qun_album", "upload_group_album", "upload_qun_album"):
            try:
                await self._call_action(action, **path_params)
                logger.info("Album upload succeeded via %s for group %s", action, group_id)
                return True
            except Exception as exc:
                logger.debug("Album upload action %s failed for %s: %s", action, group_id, exc)

        image_b64 = await self._get_base64_from_file(image_path)
        if not image_b64:
            logger.error("Unable to base64-encode image for album upload: %s", image_path)
            return False

        base64_params = dict(path_params)
        base64_params["file"] = image_b64
        for action in ("upload_image_to_qun_album", "upload_group_album", "upload_qun_album"):
            try:
                await self._call_action(action, **base64_params)
                logger.info(
                    "Album upload succeeded via %s (base64) for group %s",
                    action,
                    group_id,
                )
                return True
            except Exception as exc:
                logger.debug(
                    "Album upload action %s (base64) failed for %s: %s",
                    action,
                    group_id,
                    exc,
                )

        logger.warning("Album upload failed for group %s (%s)", group_id, image_path)
        return False

    async def get_group_album_list(self, group_id: str) -> list[dict[str, Any]]:
        """Fetch group albums with a few compatible action names."""

        def extract_list(data: Any) -> list[dict[str, Any]]:
            if not data:
                return []
            if isinstance(data, list):
                return [item for item in data if isinstance(item, dict)]
            if isinstance(data, dict):
                for key in ("albums", "album_list", "albumList", "list"):
                    value = data.get(key)
                    if isinstance(value, list):
                        return [item for item in value if isinstance(item, dict)]
                inner_data = data.get("data")
                if isinstance(inner_data, list):
                    return [item for item in inner_data if isinstance(item, dict)]
                if isinstance(inner_data, dict):
                    return extract_list(inner_data)
            return []

        actions = (
            "get_qun_album_list",
            "get_group_album_list",
            "get_group_albums",
            "get_group_root_album_list",
        )
        for action in actions:
            try:
                result = await self._call_action(action, group_id=str(group_id))
            except Exception as exc:
                logger.debug("Album list action %s failed for %s: %s", action, group_id, exc)
                continue

            albums = extract_list(result)
            if albums:
                return albums
        return []

    async def find_album_id(self, group_id: str, album_name: str) -> str | None:
        """Find an album ID by exact album name."""
        if not album_name.strip():
            return None

        albums = await self.get_group_album_list(group_id)
        for album in albums:
            name = album.get("name") or album.get("album_name") or ""
            album_id = album.get("album_id") or album.get("id") or ""
            if str(name).strip() == album_name and album_id:
                return str(album_id)

        logger.info("Album %s not found in group %s", album_name, group_id)
        return None

    async def _call_action(self, action: str, **params: Any) -> dict[str, Any] | None:
        result = await self.client.call_action(action, params)
        if result is None:
            return None
        if isinstance(result, dict):
            return result
        return dict(result)

    async def _get_base64_from_file(self, file_path: str) -> str | None:
        path = Path(file_path)
        try:
            data = await asyncio.to_thread(path.read_bytes)
        except Exception:
            logger.debug("Failed to read file for base64 upload: %s", file_path, exc_info=True)
            return None
        return f"base64://{base64.b64encode(data).decode('utf-8')}"

    def _convert_message(
        self,
        raw_message: dict[str, Any],
        group_id: str,
    ) -> UnifiedMessage | None:
        try:
            sender = raw_message.get("sender", {})
            message_chain = raw_message.get("message", [])
            if isinstance(message_chain, str):
                message_chain = [{"type": "text", "data": {"text": message_chain}}]

            contents: list[MessageContent] = []
            text_parts: list[str] = []

            for segment in message_chain:
                segment_type = segment.get("type", "")
                segment_data = segment.get("data", {})

                if segment_type == "text":
                    text = str(segment_data.get("text", ""))
                    text_parts.append(text)
                    contents.append(MessageContent(type=MessageContentType.TEXT, text=text))
                elif segment_type == "image":
                    sub_type = segment_data.get("subType", segment_data.get("sub_type"))
                    try:
                        is_sticker = int(sub_type) == 1
                    except (TypeError, ValueError):
                        is_sticker = False
                    raw_data: dict[str, Any] = {"summary": segment_data.get("summary", "")}
                    if sub_type is not None:
                        raw_data["sub_type"] = sub_type
                    contents.append(
                        MessageContent(
                            type=MessageContentType.EMOJI
                            if is_sticker
                            else MessageContentType.IMAGE,
                            url=str(segment_data.get("url", segment_data.get("file", ""))),
                            raw_data=raw_data,
                        )
                    )
                elif segment_type == "at":
                    contents.append(
                        MessageContent(
                            type=MessageContentType.AT,
                            at_user_id=str(segment_data.get("qq", "")),
                        )
                    )
                elif segment_type in {"face", "mface", "bface", "sface"}:
                    contents.append(
                        MessageContent(
                            type=MessageContentType.EMOJI,
                            emoji_id=str(segment_data.get("id", "")),
                            raw_data={"face_type": segment_type},
                        )
                    )
                elif segment_type == "reply":
                    contents.append(
                        MessageContent(
                            type=MessageContentType.REPLY,
                            raw_data={"reply_id": str(segment_data.get("id", ""))},
                        )
                    )
                elif segment_type == "forward":
                    contents.append(
                        MessageContent(type=MessageContentType.FORWARD, raw_data=segment_data)
                    )
                elif segment_type == "record":
                    contents.append(
                        MessageContent(
                            type=MessageContentType.VOICE,
                            url=str(segment_data.get("url", segment_data.get("file", ""))),
                        )
                    )
                elif segment_type == "video":
                    contents.append(
                        MessageContent(
                            type=MessageContentType.VIDEO,
                            url=str(segment_data.get("url", segment_data.get("file", ""))),
                        )
                    )
                else:
                    contents.append(
                        MessageContent(type=MessageContentType.UNKNOWN, raw_data=segment)
                    )

            reply_to_id = None
            for content in contents:
                if content.type == MessageContentType.REPLY and content.raw_data:
                    reply_to_id = str(content.raw_data.get("reply_id", ""))
                    break

            return UnifiedMessage(
                message_id=str(raw_message.get("message_id", "")),
                sender_id=str(sender.get("user_id", "")),
                sender_name=str(sender.get("nickname", "")),
                sender_card=str(sender.get("card", "")) or None,
                group_id=group_id,
                text_content="".join(text_parts),
                contents=tuple(contents),
                timestamp=int(raw_message.get("time", 0)),
                platform="onebot",
                reply_to_id=reply_to_id,
            )
        except Exception:
            logger.debug("Failed to convert message for group %s", group_id, exc_info=True)
            return None


def image_safe_name(file_path: str) -> str:
    """Return the basename used for file uploads."""
    return Path(file_path).name
