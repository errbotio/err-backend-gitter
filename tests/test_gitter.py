import importlib.metadata
import json
import pickle
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from errbot.backend_plugin_manager import BackendPluginManager
from errbot.backends.base import AWAY, ONLINE, Message
from errbot.bootstrap import CORE_BACKENDS
from errbot.core import ErrBot
from errbot.storage.shelf import ShelfStoragePlugin
from errbot.utils import entry_point_plugins, find_roots

from err_backend_gitter.gitter import (
    GITTER_MESSAGE_SIZE_LIMIT,
    GitterBackend,
    GitterBackendException,
    GitterPerson,
    GitterRoom,
    GitterRoomOccupant,
    GitterRoomThread,
    MissingRoomAttributeError,
    RoomNotFoundError,
)
from err_backend_gitter.oauth import build_authorize_url, exchange_code_for_token

BOT_USER_JSON = {
    "id": "bot-id-1",
    "username": "errbot",
    "displayName": "Err Bot",
    "url": "/errbot",
    "avatarUrlSmall": "https://avatars.example/bot-small.png",
    "avatarUrlMedium": "https://avatars.example/bot-medium.png",
}

ALICE_USER_JSON = {
    "id": "user-id-2",
    "username": "alice",
    "displayName": "Alice Example",
    "url": "/alice",
    "avatarUrlSmall": "https://avatars.example/alice-small.png",
    "avatarUrlMedium": "https://avatars.example/alice-medium.png",
}

ROOMS_JSON = [
    {
        "id": "room-group-1",
        "name": "org/general",
        "uri": "org/general",
        "url": "/org/general",
        "oneToOne": False,
        "topic": "General discussion",
    },
    {
        "id": "room-dm-alice",
        "name": "Alice Example",
        "url": "/alice",
        "oneToOne": True,
        "user": ALICE_USER_JSON,
    },
]


def _make_config(token="secret-token", message_size_limit=10000, chatroom_presence=("org/general",)):
    identity = {"token": token} if token is not None else {}
    return SimpleNamespace(
        BOT_PREFIX="!",
        BOT_ASYNC=False,
        BOT_ASYNC_POOLSIZE=10,
        BOT_ALT_PREFIX_CASEINSENSITIVE=False,
        BOT_ALT_PREFIXES=(),
        MESSAGE_SIZE_LIMIT=message_size_limit,
        BOT_IDENTITY=identity,
        CHATROOM_PRESENCE=chatroom_presence,
    )


def _mock_response(payload=None, status_code=200, text="", lines=None):
    response = MagicMock()
    response.status_code = status_code
    response.text = text
    response.json.return_value = payload
    if lines is not None:
        response.iter_lines.return_value = iter(lines)
    return response


def _make_backend(config=None):
    cfg = config or _make_config()
    with patch("requests.get", return_value=_mock_response([BOT_USER_JSON])):
        backend = GitterBackend(cfg)
    backend.plugin_manager = MagicMock()
    backend.plugin_manager.get_all_active_plugins.return_value = []
    backend.plugin_manager.activate_non_started_plugins.return_value = ""
    return backend


class TestPackaging:
    def test_entry_point_registered(self):
        eps = importlib.metadata.entry_points(group="errbot.backend_plugins")
        names = [ep.name for ep in eps]
        assert "gitter" in names

        ep = next(ep for ep in eps if ep.name == "gitter")
        plugin_cls = ep.load()
        assert plugin_cls is GitterBackend

    def test_entry_point_discovers_plug_file(self):
        paths = entry_point_plugins("errbot.backend_plugins")
        plug_files = [Path(p) / "gitter.plug" for p in paths if (Path(p) / "gitter.plug").exists()]
        assert plug_files, "Expected gitter.plug to be discoverable via errbot.backend_plugins entry point"

    def test_repo_root_discovers_plug_file(self):
        repo_root = Path(__file__).resolve().parent.parent
        roots = find_roots(str(repo_root))
        expected = str(repo_root / "src" / "err_backend_gitter")
        assert expected in roots

    def test_backend_plugin_manager_discovers_and_loads_via_entry_point(self):
        config = _make_config()
        bpm = BackendPluginManager(config, "errbot.backends", "Gitter", ErrBot, CORE_BACKENDS)
        assert bpm.plugin_info is not None
        assert bpm.plugin_info.name == "Gitter"

        with patch("requests.get", return_value=_mock_response([BOT_USER_JSON])):
            backend = bpm.load_plugin()

        assert backend.__class__.__name__ == "GitterBackend"
        assert backend.mode == "gitter"
        assert str(backend.bot_identifier) == "errbot"


class TestGitterModels:
    def test_gitter_person_properties_and_equality(self):
        person = GitterPerson.build_from_json(ALICE_USER_JSON)
        assert person.idd == "user-id-2"
        assert person.username == "alice"
        assert person.displayName == "Alice Example"
        assert person.url == "/alice"
        assert person.avatarSmall == "https://avatars.example/alice-small.png"
        assert person.avatarMedium == "https://avatars.example/alice-medium.png"
        assert person.person == "user-id-2"
        assert person.nick == "alice"
        assert person.fullname == "Alice Example"
        assert person.client == ""
        assert person.aclattr == "alice"
        assert str(person) == "alice"
        assert person == GitterPerson(username="alice")
        assert person == "alice"
        assert person != GitterPerson(username="bob")

    def test_gitter_room_occupant_group_and_direct(self):
        backend = MagicMock()
        group_room = GitterRoom(backend, "room-group-1", "org/general", "org/general")
        dm_room = GitterRoom(backend, "room-dm-alice", "/alice", "Alice Example")

        group_occ = GitterRoomOccupant.build_from_json(group_room, ALICE_USER_JSON)
        dm_occ = GitterRoomOccupant.build_from_json(dm_room, ALICE_USER_JSON)

        assert group_occ.room is group_room
        assert str(group_occ) == "alice@org/general"
        assert str(dm_occ) == "alice"
        assert group_occ == dm_occ  # same underlying person ID
        assert group_occ == "alice@org/general"
        assert group_occ != "bob@org/general"

    def test_gitter_room_join_and_follow(self):
        backend = MagicMock()
        backend.writeAPIRequest.return_value = {"id": "room-group-1"}
        room = GitterRoom(backend, "room-group-1", "org/general", "org/general")

        assert room.idd == "room-group-1"
        assert room.uri == "org/general"
        assert room.name == "org/general"
        assert room.joined is False
        assert room.exists is True
        assert str(room) == "org/general"
        assert room == GitterRoom(backend, "room-group-1", "org/general", "org/general")
        assert room != GitterRoom(backend, "room-group-2", "org/other", "org/other")

        room.join()
        backend.writeAPIRequest.assert_called_once_with("rooms", {"uri": "org/general"})
        backend.follow_room.assert_called_once_with(room)

    def test_gitter_room_join_logs_and_still_follows_on_error(self):
        backend = MagicMock()
        backend.writeAPIRequest.side_effect = GitterBackendException("API failure")
        room = GitterRoom(backend, "room-group-1", "org/general", "org/general")

        room.join()
        backend.follow_room.assert_called_once_with(room)

    def test_gitter_room_topic_results_dict_and_list(self):
        backend = MagicMock()
        room = GitterRoom(backend, "room-group-1", "org/general", "org/general")

        backend.readAPIRequest.return_value = {
            "results": [
                {"uri": "org/other", "topic": "Other"},
                {"uri": "org/general", "topic": "General discussion"},
            ]
        }
        assert room.topic == "General discussion"
        backend.readAPIRequest.assert_called_with("rooms", {"q": "org/general"})

        backend.readAPIRequest.return_value = [
            {"uri": "org/general", "topic": "List topic"},
        ]
        assert room.topic == "List topic"

    def test_gitter_room_topic_not_found(self):
        backend = MagicMock()
        backend.readAPIRequest.return_value = {"results": [{"uri": "org/other", "topic": "Other"}]}
        room = GitterRoom(backend, "room-group-1", "org/general", "org/general")

        with pytest.raises(RoomNotFoundError, match="org/general"):
            _ = room.topic

    def test_gitter_room_occupants(self):
        backend = MagicMock()
        backend.readAPIRequest.return_value = [BOT_USER_JSON, ALICE_USER_JSON]
        room = GitterRoom(backend, "room-group-1", "org/general", "org/general")

        occupants = room.occupants
        backend.readAPIRequest.assert_called_once_with("rooms/room-group-1/users")
        assert len(occupants) == 2
        assert all(isinstance(o, GitterRoomOccupant) for o in occupants)
        assert [o.nick for o in occupants] == ["errbot", "alice"]


class TestIdentifierSerialization:
    @pytest.mark.parametrize("protocol", [2, pickle.HIGHEST_PROTOCOL])
    def test_pickle_roundtrip_person_room_and_occupants(self, protocol):
        backend = _make_backend()
        person = GitterPerson.build_from_json(ALICE_USER_JSON)
        group_room = GitterRoom(backend, "room-group-1", "org/general", "org/general")
        group_room._joined = True
        dm_room = GitterRoom(backend, "room-dm-alice", "/alice", "Alice Example")
        group_occ = GitterRoomOccupant.build_from_json(group_room, ALICE_USER_JSON)
        dm_occ = GitterRoomOccupant.build_from_json(dm_room, ALICE_USER_JSON)

        restored_person = pickle.loads(pickle.dumps(person, protocol=protocol))
        assert restored_person == person
        assert person == restored_person
        assert str(restored_person) == str(person)
        assert restored_person.idd == person.idd
        assert restored_person.username == person.username
        assert restored_person.displayName == person.displayName
        assert restored_person.url == person.url
        assert restored_person.avatarSmall == person.avatarSmall
        assert restored_person.avatarMedium == person.avatarMedium
        assert restored_person.person == person.person
        assert restored_person.nick == person.nick
        assert restored_person.fullname == person.fullname
        assert restored_person.client == ""
        assert restored_person.aclattr == person.aclattr

        restored_room = pickle.loads(pickle.dumps(group_room, protocol=protocol))
        assert group_room._backend is backend
        assert restored_room._backend is None
        assert restored_room == group_room
        assert group_room == restored_room
        assert str(restored_room) == "org/general"
        assert restored_room.idd == "room-group-1"
        assert restored_room.uri == "org/general"
        assert restored_room.name == "org/general"
        assert restored_room.joined is True
        assert restored_room.exists is True
        assert restored_room.aclattr == "org/general"

        restored_group_occ = pickle.loads(pickle.dumps(group_occ, protocol=protocol))
        assert restored_group_occ == group_occ
        assert group_occ == restored_group_occ
        assert str(restored_group_occ) == "alice@org/general"
        assert restored_group_occ.person == "user-id-2"
        assert restored_group_occ.nick == "alice"
        assert restored_group_occ.fullname == "Alice Example"
        assert restored_group_occ.aclattr == "alice"
        assert isinstance(restored_group_occ.room, GitterRoom)
        assert restored_group_occ.room == group_room
        assert restored_group_occ.room._backend is None

        restored_dm_occ = pickle.loads(pickle.dumps(dm_occ, protocol=protocol))
        assert restored_dm_occ == dm_occ
        assert dm_occ == restored_dm_occ
        assert str(restored_dm_occ) == "alice"
        assert restored_dm_occ.room == dm_room
        assert restored_dm_occ.room._backend is None

    def test_shelf_storage_roundtrip(self, tmp_path):
        backend = _make_backend()
        person = GitterPerson.build_from_json(ALICE_USER_JSON)
        group_room = GitterRoom(backend, "room-group-1", "org/general", "org/general")
        dm_room = GitterRoom(backend, "room-dm-alice", "/alice", "Alice Example")
        group_occ = GitterRoomOccupant.build_from_json(group_room, ALICE_USER_JSON)
        dm_occ = GitterRoomOccupant.build_from_json(dm_room, ALICE_USER_JSON)

        storage_cfg = SimpleNamespace(BOT_DATA_DIR=str(tmp_path), STORAGE_CONFIG={})
        storage = ShelfStoragePlugin(storage_cfg).open("identifier_compliance")
        try:
            storage.set("person", person)
            storage.set("group_room", group_room)
            storage.set("group_occ", group_occ)
            storage.set("dm_occ", dm_occ)

            loaded_person = storage.get("person")
            loaded_room = storage.get("group_room")
            loaded_group_occ = storage.get("group_occ")
            loaded_dm_occ = storage.get("dm_occ")
        finally:
            storage.close()

        assert loaded_person == person
        assert loaded_room == group_room
        assert loaded_room._backend is None
        assert loaded_group_occ == group_occ
        assert str(loaded_group_occ) == "alice@org/general"
        assert loaded_group_occ.room == group_room
        assert loaded_group_occ.room._backend is None
        assert loaded_dm_occ == dm_occ
        assert str(loaded_dm_occ) == "alice"
        assert loaded_dm_occ.room == dm_room
        assert loaded_dm_occ.room._backend is None

        with patch.object(backend, "writeAPIRequest") as mock_write:
            backend.send_message(Message(body="hello after unpickle", to=loaded_room))
            mock_write.assert_called_once_with("rooms/room-group-1/chatMessages", {"text": "hello after unpickle"})


class TestGitterRoomThread:
    def test_stream_dispatches_group_message_and_keepalive(self):
        backend = _make_backend()
        backend.callback_message = MagicMock()
        room = GitterRoom(backend, "room-group-1", "org/general", "org/general")
        thread = GitterRoomThread(room, backend)

        payload = json.dumps({"id": "msg-1", "text": "hello room", "fromUser": ALICE_USER_JSON}).encode("utf-8")
        stream_resp = _mock_response(lines=[b"   ", payload])

        with patch.object(backend, "streamAPIRequest", return_value=stream_resp) as mock_stream:
            thread.stream()

        mock_stream.assert_called_once_with("rooms/room-group-1/chatMessages")
        backend.callback_message.assert_called_once()
        msg = backend.callback_message.call_args[0][0]
        assert msg.body == "hello room"
        assert msg.to is room
        assert msg.frm.nick == "alice"
        assert msg.extras["id"] == "msg-1"
        assert msg.extras["url"] == "https://gitter.im/org/general?at=msg-1"

    def test_stream_dispatches_direct_message(self):
        backend = _make_backend()
        backend.callback_message = MagicMock()
        dm_room = GitterRoom(backend, "room-dm-alice", "/alice", "Alice Example")
        thread = GitterRoomThread(dm_room, backend)

        payload = json.dumps({"id": "msg-2", "text": "hi bot", "fromUser": ALICE_USER_JSON}).encode("utf-8")
        stream_resp = _mock_response(lines=[payload])

        with patch.object(backend, "streamAPIRequest", return_value=stream_resp):
            thread.stream()

        backend.callback_message.assert_called_once()
        msg = backend.callback_message.call_args[0][0]
        assert msg.body == "hi bot"
        assert msg.to is backend.bot_identifier
        assert "url" not in msg.extras
        assert msg.frm.nick == "alice"

    def test_stream_handles_exception_without_raising(self):
        backend = _make_backend()
        room = GitterRoom(backend, "room-group-1", "org/general", "org/general")
        thread = GitterRoomThread(room, backend)

        with patch.object(backend, "streamAPIRequest", side_effect=RuntimeError("connection dropped")):
            thread.stream()  # should catch and log, not raise

    def test_reconnect_backoff_and_reset(self):
        backend = MagicMock()
        room = GitterRoom(backend, "room-group-1", "org/general", "org/general")
        thread = GitterRoomThread(room, backend)

        with patch("time.sleep") as mock_sleep, patch("random.uniform", return_value=1.0):
            thread._delay_reconnect()
            mock_sleep.assert_called_once_with(1)
            assert thread._reconnection_count == 1
            assert thread._reconnection_delay == pytest.approx(2.75)

            thread._reconnection_delay = 500
            thread._delay_reconnect()
            assert thread._reconnection_delay == pytest.approx(601.0)

        thread.reset_reconnection_count()
        assert thread._reconnection_count == 0
        assert thread._reconnection_delay == 1


class TestGitterBackend:
    def test_init_caps_message_size_limit(self):
        cfg = _make_config(message_size_limit=10000)
        backend = _make_backend(cfg)
        assert cfg.MESSAGE_SIZE_LIMIT == GITTER_MESSAGE_SIZE_LIMIT
        assert backend.mode == "gitter"
        assert backend.bot_identifier.nick == "errbot"

    def test_init_preserves_smaller_message_size_limit(self):
        cfg = _make_config(message_size_limit=2048)
        _make_backend(cfg)
        assert cfg.MESSAGE_SIZE_LIMIT == 2048

    def test_init_exits_without_token(self):
        cfg = _make_config(token=None)
        with pytest.raises(SystemExit) as exc_info:
            GitterBackend(cfg)
        assert exc_info.value.code == 1

    def test_get_bot_identifier_raises_on_invalid_user_count(self):
        cfg = _make_config()
        with patch("requests.get", return_value=_mock_response([])):
            with pytest.raises(GitterBackendException, match="Expected 1 user record"):
                GitterBackend(cfg)

    def test_api_requests_success_and_error(self):
        backend = _make_backend()

        with patch("requests.get", return_value=_mock_response({"ok": True})) as mock_get:
            assert backend.readAPIRequest("rooms", params={"q": "test"}) == {"ok": True}
            mock_get.assert_called_once_with(
                "https://api.gitter.im/v1/rooms",
                headers=backend.base_headers,
                params={"q": "test"},
            )

        with patch("requests.get", return_value=_mock_response(status_code=401, text="Unauthorized")):
            with pytest.raises(GitterBackendException, match="401:Unauthorized"):
                backend.readAPIRequest("rooms")

        stream_resp = _mock_response(status_code=200)
        with patch("requests.get", return_value=stream_resp) as mock_get:
            assert backend.streamAPIRequest("rooms/1/chatMessages") is stream_resp
            mock_get.assert_called_once_with(
                "https://stream.gitter.im/v1/rooms/1/chatMessages",
                headers=backend.base_headers,
                params=None,
                stream=True,
            )

        with patch("requests.get", return_value=_mock_response(status_code=500, text="Server Error")):
            with pytest.raises(GitterBackendException, match="500:Server Error"):
                backend.streamAPIRequest("rooms/1/chatMessages")

        with patch("requests.post", return_value=_mock_response({"id": "msg-1"})) as mock_post:
            result = backend.writeAPIRequest("rooms/1/chatMessages", {"text": "hi"})
            assert result == {"id": "msg-1"}
            _, kwargs = mock_post.call_args
            assert kwargs["headers"]["Content-Type"] == "application/json"
            assert json.loads(kwargs["data"]) == {"text": "hi"}

        with patch("requests.post", return_value=_mock_response(status_code=400, text="Bad Request")):
            with pytest.raises(GitterBackendException, match="400:Bad Request"):
                backend.writeAPIRequest("rooms/1/chatMessages", {"text": "hi"})

    def test_rooms_contacts_and_query_room(self):
        backend = _make_backend()
        with patch.object(backend, "readAPIRequest", return_value=ROOMS_JSON):
            rooms = backend.rooms()
            contacts = backend.contacts()
            found = backend.query_room("org/general")
            missing = backend.query_room("org/nonexistent")

        assert len(rooms) == 1
        assert rooms[0].uri == "org/general"
        assert len(contacts) == 1
        assert contacts[0].uri == "/alice"
        assert found is not None and found.idd == "room-group-1"
        assert missing is None

    def test_build_identifier(self):
        backend = _make_backend()
        assert backend.build_identifier("errbot") is backend.bot_identifier

        with patch.object(backend, "readAPIRequest", return_value=ROOMS_JSON):
            alice = backend.build_identifier("alice")
            assert isinstance(alice, GitterRoomOccupant)
            assert alice.nick == "alice"
            assert alice.room.idd == "room-dm-alice"

            alice_with_room = backend.build_identifier("alice@org/general")
            assert isinstance(alice_with_room, GitterRoomOccupant)
            assert alice_with_room.nick == "alice"

            room = backend.build_identifier("org/general")
            assert isinstance(room, GitterRoom)
            assert room.idd == "room-group-1"

            with pytest.raises(GitterBackendException, match="Couldn't build an identifier"):
                backend.build_identifier("unknown-target")

    def test_send_message_to_occupant_room_and_missing_room(self):
        backend = _make_backend()
        room = GitterRoom(backend, "room-group-1", "org/general", "org/general")
        occupant = GitterRoomOccupant.build_from_json(room, ALICE_USER_JSON)

        with patch.object(backend, "writeAPIRequest") as mock_write:
            msg_to_occ = Message(body="**hello**", to=occupant)
            backend.send_message(msg_to_occ)
            mock_write.assert_called_once_with("rooms/room-group-1/chatMessages", {"text": "**hello**"})

            mock_write.reset_mock()
            msg_to_room = Message(body="room msg", to=room)
            backend.send_message(msg_to_room)
            mock_write.assert_called_once_with("rooms/room-group-1/chatMessages", {"text": "room msg"})

        person_without_room = GitterPerson.build_from_json(ALICE_USER_JSON)
        with pytest.raises(MissingRoomAttributeError):
            backend.send_message(Message(body="oops", to=person_without_room))

    def test_build_reply_public_and_private(self):
        backend = _make_backend()
        room = GitterRoom(backend, "room-group-1", "org/general", "org/general")
        occupant = GitterRoomOccupant.build_from_json(room, ALICE_USER_JSON)
        incoming = Message(body="!ping", frm=occupant, to=room)

        public_reply = backend.build_reply(incoming, text="pong")
        assert public_reply.body == "pong"
        assert public_reply.frm is room
        assert public_reply.to is occupant

        with patch.object(backend, "readAPIRequest", return_value=ROOMS_JSON):
            private_reply = backend.build_reply(incoming, text="secret pong", private=True)
        assert private_reply.body == "secret pong"
        assert isinstance(private_reply.to, GitterRoomOccupant)
        assert private_reply.to.room.idd == "room-dm-alice"

    def test_follow_room_starts_thread_once(self):
        backend = _make_backend()
        room = GitterRoom(backend, "room-group-1", "org/general", "org/general")

        with patch("err_backend_gitter.gitter.GitterRoomThread") as mock_thread_cls:
            mock_thread = MagicMock()
            mock_thread_cls.return_value = mock_thread

            backend.follow_room(room)
            backend.follow_room(room)  # duplicate join ignored

        mock_thread_cls.assert_called_once_with(room, backend)
        assert mock_thread.daemon is True
        mock_thread.start.assert_called_once()

    def test_connect_callback_and_serve_once(self):
        backend = _make_backend()
        with (
            patch.object(backend, "readAPIRequest", return_value=ROOMS_JSON),
            patch.object(backend, "follow_room") as mock_follow,
            patch.object(backend, "signal_connect_to_all_plugins"),
            patch.object(backend, "disconnect_callback") as mock_disconnect,
            patch("time.sleep", side_effect=KeyboardInterrupt),
        ):
            result = backend.serve_once()

        assert result is True
        mock_follow.assert_called_once()
        assert mock_follow.call_args[0][0].uri == "/alice"
        mock_disconnect.assert_called_once()

    def test_change_presence_and_prefix_groupchat_reply(self, caplog):
        backend = _make_backend()
        with caplog.at_level("WARNING"):
            backend.change_presence()
            backend.change_presence(AWAY, "brb")
            backend.change_presence(ONLINE, "")
        assert "Presence is not implemented" in caplog.text

        msg = Message(body="hello")
        backend.prefix_groupchat_reply(msg, GitterPerson(username="alice"))
        assert msg.body == "alice: hello"


class TestOAuth:
    def test_build_authorize_url(self):
        url = build_authorize_url("my-client-id")
        assert url.startswith("https://gitter.im/login/oauth/authorize?")
        assert "client_id=my-client-id" in url
        assert "response_type=code" in url
        assert "redirect_uri=http%3A%2F%2Flocalhost%3A8080%2F" in url

    def test_exchange_code_for_token(self):
        mock_resp = _mock_response({"access_token": "tok-123"})
        with patch("requests.post", return_value=mock_resp) as mock_post:
            result = exchange_code_for_token("cid", "csec", "auth-code")

        assert result == {"access_token": "tok-123"}
        args, kwargs = mock_post.call_args
        assert args[0] == "https://gitter.im/login/oauth/token"
        assert kwargs["headers"] == {"Accept": "application/json"}
        assert kwargs["data"]["client_id"] == "cid"
        assert kwargs["data"]["client_secret"] == "csec"
        assert kwargs["data"]["code"] == "auth-code"
        assert kwargs["data"]["grant_type"] == "authorization_code"
