"""The account's connection to WhatsApp, as a linked device of the user's own number, through neonize: whatsmeow
(the Go library for WhatsApp Web's multi-device protocol) built for each system and shipped in neonize's wheels,
so installing the plugin needs no Go, Node or compiler.

While the account isn't linked, WhatsApp gives QR codes for a few minutes (the setup shows them, status.py); when
they run out the connection ends and a new one starts when the user asks. Once linked, the session is kept in
`$WHATSAPP_DATA/whatsapp.db`, so restarts don't link again. When the network or WhatsApp drops the connection
(every hour or so: a reset, a keepalive that timed out), whatsmeow connects again by itself, in this process;
one that hasn't come back after a while is replaced by a new one here. Meanwhile writes wait for it, and the
user's messages are kept until lo9i took them (inbox.py), so none is lost or answered twice. When the phone
unlinks it (or the user does, with Unlink), whatsmeow deletes the session and a new connection shows a new QR
code.

Only the user's chat with themself is read (incoming.py). The assistant writes there, and to someone else only
when the user approves it (others.py); the account never says it's online (which would stop the phone's
notifications), never shows typing and never sends read receipts."""

import asyncio
import contextlib
import logging
import re
import time
from collections import deque
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from neonize.aioze.client import NewAClient
from neonize.aioze.events import (
    ClientOutdatedEv,
    ConnectedEv,
    DisconnectedEv,
    KeepAliveRestoredEv,
    KeepAliveTimeoutEv,
    LoggedOutEv,
    MessageEv,
    PairStatusEv,
    StreamReplacedEv,
    TemporaryBanEv,
)
from neonize.proto.Neonize_pb2 import Message as MessageEvent
from neonize.proto.waCompanionReg.WAWebProtobufsCompanionReg_pb2 import DeviceProps
from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import Message
from neonize.utils.enum import Presence

from lo9i_whatsapp.daemon import DaemonUnavailableError
from lo9i_whatsapp.handlers import Download, DownloadError
from lo9i_whatsapp.inbox import Inbox
from lo9i_whatsapp.incoming import Incoming, Me, parse
from lo9i_whatsapp.link import Link, State
from lo9i_whatsapp.pacing import Pacer
from lo9i_whatsapp.port import PREFIX

logger = logging.getLogger(__name__)

DB = "whatsapp.db"
# The phone lists the link as lo9i, in Linked devices. No full history: the channel reads none of it.
DEVICE = DeviceProps(os="lo9i", platformType=DeviceProps.DESKTOP, requireFullSync=False)
# The first QR code lasts 60 seconds and the next ones 20; none for this long means they ran out.
QR_LIFETIME = 75.0
# The least time between two messages or edits the account sends.
WRITE_GAP = 1.5
# How often the QR codes are checked for having run out.
_CHECK_SECONDS = 2.0
# How long to wait before connecting again after WhatsApp couldn't be reached, at first and at most.
FIRST_RETRY, MOST_RETRY = 5.0, 300.0
# How long a write waits for a dropped connection to come back before it fails.
WRITE_WAIT = 20.0
# A dropped connection whatsmeow hasn't brought back in this long is replaced by a new one.
STUCK_SECONDS = 90.0
# How long to wait before handing a message to lo9i again while it's away, at first and at most.
FIRST_HAND_RETRY, MOST_HAND_RETRY = 2.0, 30.0
# What whatsmeow says when a write found no connection: nothing was sent, so it can be written again.
_NOT_CONNECTED = "not connected"
# The ids of the messages the assistant sent that are remembered, so they're never taken for the user's.
_SENT_KEPT = 2000

OnMessage = Callable[[str, Incoming, Download], Awaitable[None]]
NewClient = Callable[[Path], Any]


def neonize_client(db: Path) -> NewAClient:
    # whatsmeow's own log is noisy and would reach lo9i's log; warnings and errors are enough.
    for name in ("neonize", "whatsmeow", "Whatsmeow"):
        logging.getLogger(name).setLevel(logging.WARNING)
    return NewAClient(str(db), props=DEVICE)


class WhatsApp:
    def __init__(self, folder: Path, link: Link, phone: str = "", new_client: NewClient = neonize_client) -> None:
        """`phone` is the number the user entered, for a code to type; "" when none."""
        self._db = folder / DB
        folder.mkdir(parents=True, exist_ok=True)
        self._inbox = Inbox(folder)
        self._link = link
        self._phone = re.sub(r"\D", "", phone)
        self._new_client = new_client
        self._client: Any = None
        self._connection: asyncio.Task[Any] | None = None
        self._me: Me | None = None
        self._pacer = Pacer(WRITE_GAP)
        self._sent: deque[str] = deque(maxlen=_SENT_KEPT)
        # The connection should end: unlinked, or the QR codes ran out.
        self._ended = asyncio.Event()
        # WhatsApp refused the connection (a ban, an outdated version): the next one waits.
        self._refused = False
        self._new_qr = asyncio.Event()
        self._last_qr = 0.0
        # Linked and connected: writes wait for it. While whatsmeow brings a dropped connection back, when it
        # dropped.
        self._online = asyncio.Event()
        self._dropped_at: float | None = None
        # The inbox has messages to hand on.
        self._wake = asyncio.Event()
        self.on_message: OnMessage | None = None

    @property
    def chat(self) -> str:
        """The user's own chat's id, as lo9i knows it; "" while not linked."""
        return f"{self._me.phone}@s.whatsapp.net" if self._me is not None else ""

    async def run(self) -> None:
        """Keeps the account connected, and hands the user's messages to lo9i, until cancelled."""
        retry = FIRST_RETRY
        # Messages kept from before a restart go first, once connected.
        self._wake.set()
        delivering = asyncio.create_task(self._deliver())
        try:
            while True:
                if await self._connect():
                    retry = FIRST_RETRY
                else:
                    await self._pause(retry)
                    retry = min(retry * 2, MOST_RETRY)
                if self._link.now.state == State.EXPIRED:
                    await self._wait_for_new_qr()
        finally:
            delivering.cancel()
            await self._disconnect()

    # The chat's writes (port.py).

    async def send(self, text: str) -> str:
        _, me = self.account()
        return await self.write(me.jid, text)

    async def edit(self, message: str, text: str) -> None:
        await self._pacer.turn()

        async def edit(client: Any, me: Me) -> Any:
            return await client.edit_message(me.jid, message, Message(conversation=text))

        response = await self._written(edit)
        self._sent.append(response.ID)

    def account(self) -> tuple[Any, Me]:
        """neonize's client and the linked account. Raises ConnectionError while not linked."""
        if self._client is None or self._me is None:
            raise ConnectionError("WhatsApp isn't connected.")
        return self._client, self._me

    async def write(self, jid: Any, text: str) -> str:
        """A text message to `jid`, kept apart from the others the account sends; returns its id. While the
        connection is dropped it waits for it to come back (raises ConnectionError when it doesn't soon)."""
        await self._pacer.turn()

        async def send(client: Any, me: Me) -> Any:
            return await client.send_message(jid, Message(conversation=text))

        response = await self._written(send)
        self._sent.append(response.ID)
        return str(response.ID)

    async def _written(self, write: Callable[[Any, Me], Awaitable[Any]]) -> Any:
        """Runs a write once connected. One that found no connection (it dropped just then) sent nothing, so it's
        written again once the connection is back; any other failure is the write's, and isn't written again, so
        nothing is sent twice."""
        for attempt in range(2):
            await self._ready()
            client, me = self.account()
            try:
                return await write(client, me)
            except Exception as e:
                if attempt or _NOT_CONNECTED not in str(e).lower():
                    raise
                logger.info("A write found WhatsApp's connection dropped; it's written once it's back.")
                self._went_offline()
        raise AssertionError("unreachable")

    async def _ready(self) -> None:
        """Until the account is connected; raises ConnectionError when it isn't linked, or doesn't come back
        within WRITE_WAIT."""
        if self._client is None or self._me is None:
            raise ConnectionError("WhatsApp isn't connected.")
        if self._online.is_set():
            return
        try:
            await asyncio.wait_for(self._online.wait(), WRITE_WAIT)
        except TimeoutError:
            raise ConnectionError("WhatsApp's connection dropped and hasn't come back yet.") from None

    # The setup's buttons (channel.py).

    async def new_qr(self) -> None:
        self._new_qr.set()

    async def link_code(self) -> None:
        """A code to type in WhatsApp instead of scanning, for the number the user entered."""
        if not self._phone or self._link.now.state != State.WAITING or self._client is None:
            return
        try:
            code = await self._client.PairPhone(self._phone, True)
        except Exception as e:
            logger.warning("WhatsApp gave no link code: %s", e)
            await self._link.note_problem(f"WhatsApp gave no link code: {e}")
            return
        await self._link.code(str(code))

    async def unlink(self) -> None:
        """Logs the account out (WhatsApp deletes the session) and starts again with a new QR code."""
        if self._client is None or self._me is None:
            return
        try:
            await self._client.logout()
        except Exception as e:
            logger.warning("Couldn't unlink: %s", e)
            await self._link.note_problem(f"Couldn't unlink: {e}")
            return
        self._me = None
        await self._link.unlinked("")
        self._ended.set()

    # One connection.

    async def _connect(self) -> bool:
        """Runs one connection until it ends. False when WhatsApp couldn't be reached."""
        self._ended.clear()
        self._refused = False
        self._online.clear()
        self._dropped_at = None
        if self._link.now.state not in (State.STARTING, State.LINKED):
            await self._link.starting()
        client = self._client = self._new_client(self._db)
        self._subscribe(client)
        self._last_qr = time.monotonic()
        self._connection = await client.connect()
        ended = asyncio.create_task(self._ended.wait())
        watch = asyncio.create_task(self._watch())
        try:
            await asyncio.wait({self._connection, ended}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            ended.cancel()
            watch.cancel()
        if self._connection.done() and not self._connection.cancelled() and self._connection.exception():
            await self._unreachable(self._connection.exception())
            await self._disconnect()
            return False
        await self._disconnect()
        return not self._refused

    def _subscribe(self, client: Any) -> None:
        client.qr(self._guarded(self._on_qr))
        for event, handler in (
            (ConnectedEv, self._on_connected),
            (PairStatusEv, self._on_pair_status),
            (DisconnectedEv, self._on_disconnected),
            (KeepAliveTimeoutEv, self._on_keepalive_timeout),
            (KeepAliveRestoredEv, self._on_keepalive_restored),
            (LoggedOutEv, self._on_logged_out),
            (TemporaryBanEv, self._on_banned),
            (ClientOutdatedEv, self._on_outdated),
            (StreamReplacedEv, self._on_replaced),
            (MessageEv, self._on_message),
        ):
            client.event(event)(self._guarded(handler))

    async def _disconnect(self) -> None:
        self._online.clear()
        client, connection, self._client, self._connection = self._client, self._connection, None, None
        if client is None:
            return
        with contextlib.suppress(Exception):
            await client.stop()
        # A connection showing QR codes ignores the stop until they run out (whatsmeow waits for them), so it isn't
        # waited for long: its thread ends on its own, and the process ends without it (app.py).
        if connection is not None:
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await asyncio.wait_for(connection, 3)

    async def _unreachable(self, error: BaseException | None) -> None:
        logger.warning("Couldn't connect to WhatsApp: %s", error)
        await self._link.failed(f"Can't reach WhatsApp ({error}). Trying again.")

    async def _watch(self) -> None:
        """WhatsApp stops giving QR codes after a few minutes; then the QR code expired. And a dropped connection
        whatsmeow hasn't brought back for long ends, so a new one starts (run)."""
        while True:
            await asyncio.sleep(_CHECK_SECONDS)
            if self._link.now.state == State.WAITING and time.monotonic() - self._last_qr > QR_LIFETIME:
                await self._link.expired()
                self._ended.set()
                return
            if self._dropped_at is not None and time.monotonic() - self._dropped_at > STUCK_SECONDS:
                logger.warning("WhatsApp's connection hasn't come back in %.0fs; connecting anew.", STUCK_SECONDS)
                self._ended.set()
                return

    async def _wait_for_new_qr(self) -> None:
        """Until the user asks for a new QR code in the app's setup."""
        self._new_qr.clear()
        await self._new_qr.wait()
        self._new_qr.clear()

    async def _pause(self, seconds: float) -> None:
        """A new QR code asked for cuts it short."""
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._new_qr.wait(), seconds)

    # WhatsApp's events.

    async def _on_qr(self, client: Any, code: bytes) -> None:
        self._last_qr = time.monotonic()
        await self._link.waiting(code.decode())

    async def _on_connected(self, client: Any, event: Any) -> None:
        device = await client.get_me()
        self._me = Me(device.JID.User, device.LID.User)
        if self._dropped_at is not None:
            logger.info("WhatsApp's connection is back after %.0fs.", time.monotonic() - self._dropped_at)
        self._dropped_at = None
        self._online.set()
        self._wake.set()
        # A linked device that says it's online stops the phone's notifications.
        try:
            await client.send_presence(Presence.UNAVAILABLE)
        except Exception as e:
            logger.warning("Couldn't tell WhatsApp the account is away: %s", e)
        await self._link.linked(f"+{self._me.phone}", device.PushName)

    async def _on_disconnected(self, client: Any, event: Any) -> None:
        """whatsmeow connects again by itself; writes wait for it meanwhile."""
        if self._me is not None and self._dropped_at is None:
            logger.info("WhatsApp's connection dropped; whatsmeow connects again.")
        self._went_offline()

    async def _on_keepalive_timeout(self, client: Any, event: Any) -> None:
        """WhatsApp stopped answering: the connection is likely gone, though whatsmeow keeps it for a while."""
        self._went_offline()

    async def _on_keepalive_restored(self, client: Any, event: Any) -> None:
        if self._me is not None and self._dropped_at is not None:
            logger.info("WhatsApp answers again after %.0fs.", time.monotonic() - self._dropped_at)
            self._dropped_at = None
            self._online.set()
            self._wake.set()

    def _went_offline(self) -> None:
        """Only a linked connection: one showing QR codes ends when they run out (_watch)."""
        self._online.clear()
        if self._me is not None and self._dropped_at is None:
            self._dropped_at = time.monotonic()

    async def _on_pair_status(self, client: Any, event: Any) -> None:
        if event.Error:
            await self._link.note_problem(f"Linking didn't work: {event.Error}")

    async def _on_logged_out(self, client: Any, event: Any) -> None:
        self._me = None
        await self._link.unlinked("WhatsApp unlinked this computer, from the phone or after a long time away.")
        self._ended.set()

    async def _on_banned(self, client: Any, event: Any) -> None:
        await self._link.failed(
            "WhatsApp has banned this account from linked devices for a while. The phone says until when."
        )
        self._refuse()

    async def _on_outdated(self, client: Any, event: Any) -> None:
        await self._link.failed("WhatsApp says this version is too old. Update the WhatsApp plugin in Plugins.")
        self._refuse()

    async def _on_replaced(self, client: Any, event: Any) -> None:
        await self._link.failed("Another program connected with this link. Turn it off, or unlink and link again.")
        self._refuse()

    def _refuse(self) -> None:
        """WhatsApp won't keep this connection: it ends, and the next one waits."""
        self._refused = True
        self._ended.set()

    async def _on_message(self, client: Any, event: Any) -> None:
        """Kept in the inbox at once, to hand on in order (_deliver); one WhatsApp delivered again is left
        alone."""
        if self._me is None or parse(event, self._me, set(self._sent)) is None:
            return
        if not self._inbox.add(event.Info.ID, event.SerializePartialToString()):
            logger.info("WhatsApp delivered a message again; it was handled already.")
            return
        self._wake.set()

    async def _deliver(self) -> None:
        """Hands the inbox's messages to lo9i one at a time, in order, each once connected and until lo9i took
        it: while lo9i is away (restarting) it's tried again, waiting longer each time. One kept for longer than
        the age messages are taken at is given up on, and the user told."""
        retry = FIRST_HAND_RETRY
        while True:
            await self._wake.wait()
            self._wake.clear()
            for message_id, data in self._inbox.pending():
                await self._online.wait()
                try:
                    await self._hand(_event(data))
                except DaemonUnavailableError as e:
                    logger.warning("lo9i didn't take a WhatsApp message (%s); trying again in %.0fs.", e, retry)
                    await asyncio.sleep(retry)
                    retry = min(retry * 2, MOST_HAND_RETRY)
                    self._wake.set()
                    break
                except Exception:
                    logger.exception("Handling a WhatsApp message failed")
                retry = FIRST_HAND_RETRY
                self._inbox.done(message_id)

    async def _hand(self, event: MessageEvent) -> None:
        if self._me is None or self.on_message is None:
            raise DaemonUnavailableError("WhatsApp isn't linked yet")
        incoming = parse(event, self._me, set(self._sent))
        if incoming is None:
            logger.warning("A WhatsApp message waited too long for lo9i; it's given up on.")
            with contextlib.suppress(Exception):
                await self.send(f"{PREFIX}⚠️ The assistant was away for long and missed a message. Send it again.")
            return

        async def download() -> bytes:
            return await _download(self.account()[0], event.Message)

        await self.on_message(self.chat, incoming, download)

    def _guarded(self, handler: Callable[..., Awaitable[None]]) -> Callable[..., Awaitable[None]]:
        """neonize runs handlers from its own thread, where what they raise is lost: it's logged here. An ended
        connection's events (a QR code it still shows) are ignored."""

        async def guarded(client: Any, event: Any) -> None:
            if client is not self._client:
                return
            try:
                await handler(client, event)
            except Exception:
                logger.exception("Handling a WhatsApp event failed")

        return guarded


def _event(data: bytes) -> MessageEvent:
    event = MessageEvent()
    event.MergeFromString(data)
    return event


async def _download(client: Any, message: Message) -> bytes:
    try:
        return bytes(await client.download_any(message))
    except Exception as e:
        raise DownloadError(str(e)) from e
