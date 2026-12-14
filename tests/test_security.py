"""Offline regression tests. No real credentials, accounts or payment traffic."""
from __future__ import annotations

import atexit
import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import importlib
import os
from pathlib import Path
import platform
import sys
import tarfile
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
platform.uname()  # Cache Windows platform metadata before denying subprocesses.
importlib.import_module("aiohttp")
importlib.import_module("pyrogram")

_bootstrap = tempfile.TemporaryDirectory(prefix="arch-security-import-")
atexit.register(_bootstrap.cleanup)
os.environ.update(BOT_TOKEN="offline-test-token", ADMIN_IDS="1",
                  DATA_DIR=_bootstrap.name, LOG_CHAT_ID="", LOG_FEED="",
                  CASHIER_TOKEN="", CLOUDTIPS_LAYOUT="", XROCKET_API_KEY="",
                  PYTHONDONTWRITEBYTECODE="1")


def deny_external_io(event, args):
    # Windows implements socketpair with a loopback connection for asyncio's
    # internal wake-up pipe. This is not application network traffic.
    if event == "socket.connect":
        caller = sys._getframe(1)
        if caller.f_code.co_name == "socketpair" and Path(caller.f_code.co_filename).name == "socket.py":
            return
    if event in ("socket.connect", "socket.getaddrinfo", "subprocess.Popen"):
        raise RuntimeError("network and child processes are disabled in security tests")


sys.addaudithook(deny_external_io)
with patch("dotenv.load_dotenv", return_value=False):
    import backups
    import billing
    import binding
    import captcha
    import cashier
    import config
    import cooldowns
    import events
    import gate
    import guard
    import history
    import main
    import metrics
    import monitor
    import notes
    import promos
    import report
    import referrals
    import state_store
    import subs
    import target_analysis
    import users
    import web_report
    import xrocket

BASE_SETTINGS = config.settings


class FakeAPI:
    def __init__(self):
        self.calls = []

    async def call(self, http, method, **kwargs):
        self.calls.append((method, kwargs))
        return {"message_id": 1}


class SecurityTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="arch-security-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.settings = replace(BASE_SETTINGS, root=self.root,
                                sessions_dir=self.root / "sessions", logs_dir=self.root / "logs",
                                xrocket_key="offline-key", cloudtips_layout="offline-layout")
        modules = (billing, binding, captcha, cashier, cooldowns, events, guard,
                   history, main, metrics,
                   target_analysis,
                   notes, promos, referrals, subs, users, xrocket)
        for module in modules:
            self.start_patch(patch.object(module, "settings", self.settings))
        for module, attribute, filename in (
            (subs, "SUBS_FILE", "subs.json"), (subs, "LEDGER_FILE", "payments.jsonl"),
            (subs, "FOREVER_FILE", "forever.json"), (billing, "PENDING_FILE", "ct_pending.json"),
            (xrocket, "PENDING_FILE", "xrocket_pending.json"),
            (cashier, "USED_FILE", "stars_used.json"), (cashier, "PENDING_FILE", "stars_pending.json"),
            (binding, "PATH", "channel.json"), (captcha, "PATH", "verified.json"),
            (users, "FILE", "users.json"), (users, "LEGACY", "refs.json"),
            (notes, "FILE", "notes.json"), (promos, "FILE", "promos.json"),
            (referrals, "REFS_FILE", "refs.json"), (metrics, "FILE", "metrics.json"),
            (history, "FILE", "history.json"),
            (guard, "FILE", "allowlist.json"),
            (cooldowns, "COOLDOWN_FILE", "method_cooldown.json"),
        ):
            self.start_patch(patch.object(module, attribute, self.root / filename))
        self.start_patch(patch.object(captcha, "_verified", None))
        self.start_patch(patch.object(binding, "_state", {"loaded": False, "id": 0, "title": "", "legacy": ""}))
        self.start_patch(patch.object(metrics, "_state", None))
        self.start_patch(patch.object(billing, "_lock", asyncio.Lock()))
        self.start_patch(patch.object(xrocket, "_lock", asyncio.Lock()))
        self.start_patch(patch.object(events, "paid"))
        self.api = FakeAPI()
        self.start_patch(patch.object(main, "api", self.api))
        self.start_patch(patch.object(main, "http", object()))
        self.start_patch(patch.object(main, "AWAIT_ADMIN", {}))
        self.start_patch(patch.object(main, "ACTIVE_JOBS", {}))

    def start_patch(self, manager):
        value = manager.start()
        self.addCleanup(manager.stop)
        return value

    def card(self, ident="a", uid=2, key="d1", age=0):
        return {"uid": uid, "plan": key, "amount": subs.rub_price(key) + 0.12,
                "txn": ident, "sid": ident, "ts": time.time() - age}

    def crypto(self, ident="a", uid=2, age=0):
        return {"uid": uid, "plan": "d1", "amount_rub": 50, "amount_usd": 0.5,
                "invoice_id": ident, "ts": time.time() - age}

    def test_config_has_no_implicit_owner(self):
        with patch.dict(os.environ, {"BOT_TOKEN": "test"}, clear=True):
            with self.assertRaises(SystemExit): config._load()

    def test_only_explicit_session_auth_failures_are_pruned(self):
        revoked = type("SessionRevoked", (Exception,), {})
        timeout = TimeoutError("network timeout")
        self.assertTrue(main.permanently_invalid_session(revoked()))
        self.assertFalse(main.permanently_invalid_session(timeout))

    def test_config_rejects_bad_admin_and_log_id(self):
        for value in ("abc", "-1", "0", "1,bad"):
            with self.subTest(value=value), patch.dict(os.environ, {"BOT_TOKEN": "test", "ADMIN_IDS": value}, clear=True):
                with self.assertRaises(SystemExit): config._load()
        with patch.dict(os.environ, {"BOT_TOKEN": "test", "ADMIN_IDS": "1", "LOG_CHAT_ID": "bad"}, clear=True):
            with self.assertRaises(SystemExit): config._load()
        with patch.dict(os.environ, {"BOT_TOKEN": "test", "ADMIN_IDS": "1",
                                          "MONITOR_LOG_CHAT_ID": "bad"}, clear=True):
            with self.assertRaises(SystemExit):
                config._load()

    def test_unconfigured_destinations_are_disabled(self):
        with patch.dict(os.environ, {"BOT_TOKEN": "test", "ADMIN_IDS": "1"}, clear=True):
            result = config._load()
        self.assertEqual(
            (result.log_channel_id, result.monitor_log_channel_id,
             result.feed_chat, result.channel_link, result.cloudtips_layout),
            (0, 0, "", "", ""),
        )

    async def test_dead_target_uses_dedicated_monitor_log(self):
        monitor_log = -1004458766049
        other_log = -1009999999999
        self.start_patch(patch.object(
            main, "settings",
            replace(self.settings, monitor_log_channel_id=monitor_log,
                    log_channel_id=other_log),
        ))
        await main.notify_gone({
            "chat_id": 2,
            "subscribers": [2],
            "kind": "user",
            "target": "@dead_target",
            "owner": 777,
            "label": "@dead_target",
        })
        destinations = [kwargs["chat_id"] for method, kwargs in self.api.calls
                        if method == "sendMessage"]
        self.assertIn(monitor_log, destinations)
        self.assertNotIn(other_log, destinations)

    async def test_unconfigured_feed_sends_nothing(self):
        self.start_patch(patch.object(events, "_api", self.api))
        self.start_patch(patch.object(events, "_http", object()))
        self.start_patch(patch.object(events, "_chat", -123))
        self.assertEqual(await events.resolve(), 0)
        await events._deliver("private financial data")
        self.assertEqual(self.api.calls, [])

    async def test_feed_failure_has_no_implicit_recipient(self):
        api = type("API", (), {"call": AsyncMock(side_effect=RuntimeError("failure"))})()
        self.start_patch(patch.object(events, "_api", api))
        self.start_patch(patch.object(events, "_http", object()))
        self.start_patch(patch.object(events, "_chat", -123))
        await events._deliver("private data")
        self.assertEqual(api.call.await_count, 1)

    async def test_admin_input_rejects_group_and_wrong_author(self):
        main.AWAIT_ADMIN[-123] = (1, "grant")
        main.AWAIT_ADMIN[1] = (1, "grant")
        await main.admin_input(-123, 1, "2")
        await main.admin_input(1, 2, "2")
        self.assertEqual(subs.load(), {})
        self.assertIn(1, main.AWAIT_ADMIN)
        self.assertEqual(self.api.calls, [])

    async def test_admin_private_grant_and_revoke_work(self):
        main.AWAIT_ADMIN[1] = (1, "grant")
        await main.admin_input(1, 1, "2")
        self.assertEqual(subs.status(2)[0], "forever")
        main.AWAIT_ADMIN[1] = (1, "revoke")
        await main.admin_input(1, 1, "2")
        self.assertFalse(subs.active(2))

    def test_case_log_search_requires_an_exact_case_tag(self):
        self.settings.logs_dir.mkdir(parents=True, exist_ok=True)
        report = self.settings.logs_dir / "report_20261214_120000.txt"
        report.write_text(
            "ARCH V3 — отчёт об обработке\nCase ID: ARCH-A1B2C3D4\n",
            encoding="utf-8",
        )
        self.assertEqual(main.normalize_case_tag("arch-a1b2c3d4"), "ARCH-A1B2C3D4")
        self.assertIsNone(main.normalize_case_tag("ARCH-A1B2C3D"))
        self.assertIsNone(main.normalize_case_tag("ARCH-A1B2C3D4/../secret"))
        found = main.search_case_log("arch-a1b2c3d4")
        self.assertIsNotNone(found)
        self.assertEqual(found[0].name, report.name)
        self.assertIn("Case ID: ARCH-A1B2C3D4", found[1])

    async def test_group_admin_callback_cannot_open_form(self):
        await main.handle_callback({"id": "cb", "from": {"id": 1}, "data": "admin:grant",
                                    "message": {"message_id": 1, "chat": {"id": -123}}})
        self.assertEqual(main.AWAIT_ADMIN, {})

    async def test_channel_post_cannot_rebind_access(self):
        await main.handle_channel_post({"chat": {"id": -123, "title": "untrusted"}})
        self.assertIsNone(binding.channel_id())

    def test_backup_exports_state_without_credentials(self):
        for name in ("subs.json", "payments.jsonl", ".env", "railway.env", "main.py", ".state_key"):
            (self.root / name).write_text("{}", encoding="utf-8")
        for folder in (".git", "sessions", "logs", "seed"):
            (self.root / folder).mkdir()
            (self.root / folder / "secret").write_text("secret", encoding="utf-8")
        archive = backups.pack_state(self.root)
        with tarfile.open(archive) as tar:
            self.assertEqual(set(tar.getnames()), {"subs.json", "payments.jsonl"})
            self.assertTrue(all(member.mode == 0o600 for member in tar.getmembers()))

    def test_backup_refuses_symlink_and_removes_partial_archive(self):
        other = self.root / ".env"
        other.write_text("secret", encoding="utf-8")
        try:
            (self.root / "subs.json").symlink_to(other)
        except OSError:
            self.skipTest("symlink creation unavailable on this Windows account")
        with self.assertRaises(state_store.StateError): backups.pack_state(self.root)
        self.assertEqual(list(self.root.glob("state_backup_*")), [])

    def test_backup_symlink_guard_without_os_privileges(self):
        (self.root / "subs.json").write_text("{}", encoding="utf-8")
        original = Path.is_symlink
        def linked(path):
            return path.name == "subs.json" or original(path)
        with patch.object(Path, "is_symlink", linked):
            with self.assertRaises(state_store.StateError): backups.pack_state(self.root)
        self.assertEqual(list(self.root.glob("state_backup_*")), [])

    def test_corrupt_store_recovers_and_preserves_damaged_bytes(self):
        subs.extend(2, 7)
        expected = subs.load()
        subs.SUBS_FILE.write_text("{broken", encoding="utf-8")
        self.assertEqual(subs.load(), expected)
        copies = list(self.root.glob("subs.json.corrupt-*"))
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0].read_text(), "{broken")

    def test_corrupt_store_without_backup_blocks_writes(self):
        subs.SUBS_FILE.write_text("{broken", encoding="utf-8")
        with self.assertRaises(state_store.StateError): subs.extend(2, 1)
        self.assertEqual(subs.SUBS_FILE.read_text(), "{broken")

    def test_missing_primary_recovers_from_backup(self):
        subs.extend(2, 7)
        expected = subs.load()
        subs.SUBS_FILE.unlink()
        self.assertEqual(subs.load(), expected)

    def test_invalid_shape_recovers_without_silent_reset(self):
        subs.extend(2, 1)
        subs.SUBS_FILE.write_text('{"2":42}', encoding="utf-8")
        self.assertTrue(subs.active(2))

    def test_failed_replace_keeps_previous_valid_state(self):
        subs.extend(2, 1)
        expected = subs.load()
        with patch("state_store.os.replace", side_effect=OSError("disk failure")):
            with self.assertRaises(OSError): subs.extend(2, 7)
        self.assertEqual(subs.load(), expected)
        self.assertEqual(list(self.root.glob("*.tmp")), [])

    def test_lifetime_survives_purchase_and_referral(self):
        subs.grant_forever(2)
        subs.activate(2, "d1", "test", 50, "RUB")
        subs.extend(2, 1, method="referral")
        self.assertEqual(subs.status(2)[0], "forever")

    def test_premium_has_independent_term(self):
        subs.activate(2, "d7", "test", 200, "RUB")
        before = subs.load()["2"]["until"]
        subs.activate(2, "premium", "stars", 400, "XTR", payment_id="premium")
        self.assertEqual(subs.load()["2"]["until"], before)
        self.assertTrue(subs.premium_active(2))

    def test_payment_replay_is_idempotent_and_ledger_unique(self):
        first = subs.activate(2, "d1", "stars", 50, "XTR", payment_id="once")
        again = subs.activate(2, "d1", "stars", 50, "XTR", payment_id="once")
        self.assertEqual(first, again)
        self.assertEqual(len(subs.LEDGER_FILE.read_text().splitlines()), 1)

    def test_payment_cannot_be_reassigned_to_other_user(self):
        subs.activate(2, "d1", "stars", 50, "XTR", payment_id="once")
        with self.assertRaises(ValueError):
            subs.activate(3, "d1", "stars", 50, "XTR", payment_id="once")
        self.assertNotIn("3", subs.load())

    def test_revoke_keeps_receipt_and_blocks_replay(self):
        subs.activate(2, "d1", "stars", 50, "XTR", payment_id="once")
        subs.revoke(2)
        subs.activate(2, "d1", "stars", 50, "XTR", payment_id="once")
        self.assertFalse(subs.active(2))

    def test_ledger_failure_retry_does_not_extend_twice(self):
        with patch.object(subs, "_ledger", side_effect=OSError("ledger failure")):
            with self.assertRaises(OSError):
                subs.activate(2, "d1", "stars", 50, "XTR", payment_id="once")
        before = subs.load()["2"]["until"]
        subs.activate(2, "d1", "stars", 50, "XTR", payment_id="once")
        self.assertEqual(subs.load()["2"]["until"], before)
        self.assertEqual(len(subs.LEDGER_FILE.read_text().splitlines()), 1)

    def test_partial_ledger_tail_does_not_swallow_next_payment(self):
        subs.LEDGER_FILE.write_text('{"partial":', encoding="utf-8")
        subs.activate(2, "d1", "stars", 50, "XTR", payment_id="new")
        lines = subs.LEDGER_FILE.read_text().splitlines()
        self.assertEqual(json.loads(lines[-1])["payment_id"], "stars:new")

    def test_threaded_payment_replays_preserve_exact_entitlements(self):
        def apply(index):
            subs.activate(2, "d1", "stars", 50, "XTR", payment_id=str(index % 10))
        with ThreadPoolExecutor(max_workers=4) as executor:
            list(executor.map(apply, range(30)))
        rec = subs.load()["2"]
        self.assertEqual(len(rec["_payments"]), 10)
        self.assertEqual(len(subs.LEDGER_FILE.read_text().splitlines()), 10)
        self.assertAlmostEqual(rec["until"], time.time() + 10 * 86400, delta=30)

    async def test_two_paid_card_invoices_both_credit(self):
        billing._save_pending({"a": self.card("a"), "b": self.card("b", key="d7")})
        self.start_patch(patch.object(billing, "_card_status", AsyncMock(return_value="success")))
        self.assertTrue(await billing.card_check(self.api, object(), 2))
        self.assertEqual(billing._load_pending(), {})
        self.assertGreater(subs.load()["2"]["until"], time.time() + 7.99 * 86400)

    async def test_card_create_and_poller_cannot_overwrite_each_other(self):
        billing._save_pending({"old": self.card("old")})
        entered, release = asyncio.Event(), asyncio.Event()
        async def create(amount):
            entered.set()
            await release.wait()
            return "new", "new", "https://example.invalid/invoice"
        self.start_patch(patch.object(billing, "_card_create", create))
        self.start_patch(patch.object(billing, "_card_status", AsyncMock(return_value="success")))
        creating = asyncio.create_task(billing.card_invoice(3, "d1"))
        await entered.wait()
        checking = asyncio.create_task(billing.card_check(self.api, object(), 2))
        await asyncio.sleep(0)
        release.set()
        await asyncio.gather(creating, checking)
        self.assertEqual(set(billing._load_pending()), {"new"})
        self.assertTrue(subs.active(2))

    async def test_failed_manual_card_grant_keeps_pending(self):
        billing._save_pending({"a": self.card("a")})
        with patch.object(billing, "_settle", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                await billing.settle_amount(self.api, object(), self.card()["amount"])
        self.assertIn("a", billing._load_pending())

    async def test_card_cleanup_failure_retry_credits_once(self):
        billing._save_pending({"a": self.card("a")})
        self.start_patch(patch.object(billing, "_card_status", AsyncMock(return_value="success")))
        with patch.object(billing, "_save_pending", side_effect=OSError("disk full")):
            with self.assertRaises(OSError): await billing.card_check(self.api, object(), 2)
        before = subs.load()["2"]["until"]
        await billing.card_check(self.api, object(), 2)
        self.assertEqual(subs.load()["2"]["until"], before)
        self.assertEqual(billing._load_pending(), {})

    async def test_old_paid_card_and_crypto_are_reconciled(self):
        billing._save_pending({"a": self.card("a", age=99999)})
        xrocket._save({"b": self.crypto("b", age=99999)})
        self.start_patch(patch.object(billing, "_card_status", AsyncMock(return_value="success")))
        self.start_patch(patch.object(xrocket, "_status", AsyncMock(return_value=("paid", {}))))
        await billing._poll_once(self.api, object())
        await xrocket.poll_once(self.api, object())
        self.assertGreater(subs.load()["2"]["until"], time.time() + 1.99 * 86400)
        self.assertEqual(billing._load_pending(), {})
        self.assertEqual(xrocket._load(), {})

    async def test_old_unknown_invoices_remain_for_review(self):
        billing._save_pending({"a": self.card("a", age=99999)})
        xrocket._save({"b": self.crypto("b", age=99999)})
        self.start_patch(patch.object(billing, "_card_status", AsyncMock(return_value="wait")))
        self.start_patch(patch.object(xrocket, "_status", AsyncMock(return_value=("wait", {}))))
        await billing._poll_once(self.api, object())
        await xrocket.poll_once(self.api, object())
        self.assertIn("a", billing._load_pending())
        self.assertIn("b", xrocket._load())

    async def test_crypto_cleanup_failure_retry_credits_once(self):
        xrocket._save({"a": self.crypto("a")})
        self.start_patch(patch.object(xrocket, "_status", AsyncMock(return_value=("paid", {}))))
        with patch.object(xrocket, "_save", side_effect=OSError("disk full")):
            with self.assertRaises(OSError): await xrocket.check_user(self.api, object(), 2)
        before = subs.load()["2"]["until"]
        await xrocket.check_user(self.api, object(), 2)
        self.assertEqual(subs.load()["2"]["until"], before)

    async def test_direct_stars_validate_currency_and_deduplicate(self):
        payment = {"invoice_payload": "sub:d1:2", "total_amount": 50,
                   "currency": "XTR", "telegram_payment_charge_id": "charge"}
        await billing.stars_paid(self.api, object(), {"chat": {"id": 2}}, payment)
        before = subs.load()["2"]["until"]
        await billing.stars_paid(self.api, object(), {"chat": {"id": 2}}, payment)
        self.assertEqual(subs.load()["2"]["until"], before)
        await billing.stars_paid(self.api, object(), {"chat": {"id": 3}},
                                 {**payment, "currency": "RUB", "invoice_payload": "sub:d1:3"})
        self.assertNotIn("3", subs.load())

    async def test_till_seen_write_failure_retry_credits_once(self):
        class TillAPI:
            async def call(self, http, method, **kwargs):
                return {"transactions": [{"id": "tx", "amount": 50,
                        "source": {"type": "user", "transaction_type": "invoice_payment",
                                   "invoice_payload": "star:d1:2"}}]}
        till = cashier.Till("", self.api)
        till.api, till.http = TillAPI(), object()
        with patch.object(cashier, "_save_seen", side_effect=OSError("disk full")):
            with self.assertRaises(OSError): await till._grant_once()
        before = subs.load()["2"]["until"]
        await till._grant_once()
        self.assertEqual(subs.load()["2"]["until"], before)
        self.assertIn("tx", cashier._seen())

    async def test_stars_transaction_pages_are_all_reconciled(self):
        offsets = []
        class TillAPI:
            async def call(self, http, method, **kwargs):
                offsets.append(kwargs["offset"])
                if kwargs["offset"] == 0:
                    return {"transactions": [{"id": str(i)} for i in range(100)]}
                return {"transactions": [{"id": "paid", "amount": 50,
                        "source": {"type": "user", "transaction_type": "invoice_payment",
                                   "invoice_payload": "star:d1:2"}}]}
        till = cashier.Till("", self.api)
        till.api, till.http = TillAPI(), object()
        await till._grant_once()
        self.assertEqual(offsets, [0, 100])
        self.assertTrue(subs.active(2))

    async def test_pre_checkout_rejects_bad_currency(self):
        calls = []
        class TillAPI:
            async def call(self, http, method, **kwargs):
                if method == "getUpdates":
                    if calls: raise asyncio.CancelledError()
                    return [{"update_id": 1, "pre_checkout_query": {
                        "id": "q", "invoice_payload": "star:d1:2",
                        "currency": "RUB", "total_amount": 50}}]
                calls.append(kwargs)
                return True
        till = cashier.Till("", self.api)
        till.api, till.http = TillAPI(), object()
        with self.assertRaises(asyncio.CancelledError): await till.poller()
        self.assertFalse(calls[0]["ok"])

    async def test_crypto_creation_and_polling_preserve_new_invoice(self):
        xrocket._save({"old": self.crypto("old")})
        self.start_patch(patch.object(xrocket, "usd_amount", AsyncMock(return_value=0.5)))
        self.start_patch(patch.object(xrocket, "_api", AsyncMock(return_value=(200, {
            "id": "new", "links": {"telegramBotLink": "https://example.invalid/invoice"}}))))
        self.start_patch(patch.object(xrocket, "_status", AsyncMock(return_value=("paid", {}))))
        await asyncio.gather(xrocket.create_invoice(3, "d1", object()),
                             xrocket.check_user(self.api, object(), 2))
        remaining = list(xrocket._load().values())
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0]["uid"], 3)
        self.assertTrue(subs.active(2))

    async def test_application_startup_and_shutdown_with_fake_api(self):
        from unittest.mock import Mock
        api = FakeAPI()
        original = api.call
        async def call(http, method, **kwargs):
            if method == "getMe": return {"id": 99, "username": "OfflineTestBot"}
            return await original(http, method, **kwargs)
        api.call = call
        self.start_patch(patch.object(main, "api", api))
        self.start_patch(patch.object(main, "settings", replace(self.settings, run_deadline=0.01)))
        self.start_patch(patch.object(main, "acquire_instance_lock"))
        self.start_patch(patch.object(main.guard, "seed"))
        self.start_patch(patch.object(main, "poll_loop", AsyncMock()))
        self.start_patch(patch.object(billing, "cloudtips_loop", AsyncMock()))
        self.start_patch(patch.object(xrocket, "loop", AsyncMock()))
        self.start_patch(patch.object(main, "watcher", Mock(items=[], loop=AsyncMock())))
        await main.main()
        self.assertTrue(main.http.closed)

    async def test_private_menu_keeps_working(self):
        self.start_patch(patch.object(captcha, "is_verified", return_value=True))
        self.start_patch(patch.object(main, "permitted", AsyncMock(return_value=True)))
        menu = AsyncMock(return_value={"message_id": 1})
        self.api.send_menu = menu
        await main.handle_message({"message_id": 1, "chat": {"id": 2},
                                   "from": {"id": 2}, "text": "/start"})
        menu.assert_awaited_once()

    async def test_group_message_is_rejected_without_creating_state(self):
        await main.handle_message({"message_id": 1, "chat": {"id": -20},
                                   "from": {"id": 2}, "text": "/start"})
        self.assertIn(("sendMessage", {"chat_id": -20,
                                        "text": main.ui.private_only_caption(),
                                        "parse_mode": "HTML"}), self.api.calls)
        self.assertNotIn(-20, main.WAITING)

    async def test_single_channel_gate_does_not_require_log_channel(self):
        self.start_patch(patch.object(main.access, "enabled", return_value=True))
        self.start_patch(patch.object(main.log_access, "enabled", return_value=False))
        self.start_patch(patch.object(main.access, "issue",
                                      AsyncMock(return_value="https://example.invalid/invite")))
        self.start_patch(patch.object(main.access, "revoke_later", AsyncMock()))
        paint = AsyncMock()
        self.start_patch(patch.object(main, "paint", paint))
        await main.show_gate(2)
        paint.assert_awaited_once_with(
            2, None, main.ui.gate_single_caption(),
            main.ui.gate_single_buttons("https://example.invalid/invite"),
        )

    def test_web_200_form_is_not_success(self):
        self.assertEqual(
            web_report.response_verdict(200, '<form id="support_form"><textarea name="message"></textarea></form>'),
            (False, "support form returned without confirmation"),
        )
        self.assertEqual(web_report.response_verdict(200, "Thank you, your message was sent."), (True, "ok"))

    def test_private_message_links_use_message_reporting(self):
        self.assertEqual(
            report.message_reference("https://t.me/c/123456/78"),
            ("-100123456", 78),
        )
        self.assertEqual(
            report.kind_for_target("channel", "https://t.me/c/123456/78"),
            "message",
        )

    def test_forwarded_targets_are_imported(self):
        self.assertEqual(
            main.forwarded_target({
                "forward_origin": {
                    "type": "channel", "message_id": 77,
                    "chat": {"id": -100123, "username": "news"},
                },
            }),
            ("message", "https://t.me/news/77"),
        )
        self.assertEqual(
            main.forwarded_target({
                "forward_origin": {
                    "type": "user",
                    "sender_user": {"id": 9, "username": "alice", "is_bot": False},
                },
            }),
            ("user", "@alice"),
        )

    async def test_preview_without_sessions_is_syntax_only(self):
        class EmptyPool:
            @staticmethod
            def names():
                return []

        preview = await report.preview_target(
            EmptyPool(), "message", "https://t.me/news/77"
        )
        self.assertEqual(preview["status"], "syntax")
        self.assertEqual(preview["kind"], "message")

    def test_target_analysis_bounds_and_freshness_proxy(self):
        result = target_analysis._parse(
            '{"score": 140, "confidence": -4, "reason": "fresh", "signals": ["x"]}'
        )
        self.assertEqual(result["score"], 100)
        self.assertEqual(result["confidence"], 0)
        score, signal = target_analysis._age_score({"entity_id": -8000000000})
        self.assertEqual(score, 68)
        self.assertIn("Telegram ID", signal)

    def test_unknown_report_menu_does_not_pick_arbitrary_reason(self):
        result = SimpleNamespace(options=[
            SimpleNamespace(text="Report by report id", option=b"meta"),
            SimpleNamespace(text="A label Telegram added later", option=b"new"),
        ])
        self.assertIsNone(report._pick_option(result, "spam"))

    def test_migration_does_not_restore_revoked_lifetime(self):
        subs.grant_forever(2)
        subs.revoke(2)
        self.assertFalse(subs.grant_forever(2, method="migrate"))
        self.assertFalse(subs.active(2))

    async def test_expired_membership_cache_cannot_authorize(self):
        instance = gate.Gate(self.api, (), -123)
        instance._cache[2] = (time.monotonic() - 86400, True)
        instance._status = AsyncMock(side_effect=RuntimeError("outage"))
        self.assertFalse(await instance.allowed(object(), 2))
        self.assertFalse(await instance.allowed(object(), 2, refresh=True))

    async def test_disabled_secondary_channel_does_not_reuse_primary(self):
        binding.bind(-456, "primary")
        self.assertFalse(gate.Gate(self.api, (), 0).enabled())
        self.assertTrue(await main.member_of_log_channel(2))

    def test_promo_and_template_roundtrip_and_recovery(self):
        self.assertTrue(promos.create("HELLO", "days", 7))
        self.assertEqual(promos.activate(2, "HELLO")["status"], "days")
        self.assertTrue(subs.active(2))
        self.assertEqual(promos.activate(2, "HELLO")["status"], "used")
        self.assertTrue(notes.add(2, "Saved template")[0])
        notes.FILE.write_text("broken", encoding="utf-8")
        self.assertEqual(notes.items(2)[0]["text"], "Saved template")

    def test_history_roundtrip_and_stats(self):
        entry = history.add(2, "https://t.me/example/42", "message", "spam",
                            "my note", {"ok": 2, "failed": 1,
                                         "total": 3, "elapsed": 1.2})
        self.assertEqual(history.get(2, entry["id"])["target"],
                         "https://t.me/example/42")
        stats = history.stats(2)
        self.assertEqual(stats["count"], 1)
        self.assertAlmostEqual(stats["rate"], 200 / 3)
        self.assertIn("Успешно", main.ui.sending_caption(1, 2, 3, 2, 1, 1.0))
        history.clear(2)
        self.assertEqual(history.items(2), [])

    def test_audience_and_captcha_recover(self):
        users.touch(2)
        captcha.mark(2)
        users.FILE.write_text("broken", encoding="utf-8")
        captcha.PATH.write_text("broken", encoding="utf-8")
        captcha._verified = None
        self.assertEqual(users.all_ids(), [2])
        self.assertTrue(captcha.is_verified(2))

    async def test_report_jobs_run_outside_update_dispatch(self):
        release = asyncio.Event()

        async def slow_job(*args, **kwargs):
            await release.wait()

        with patch.object(main, "run_job", side_effect=slow_job):
            self.assertTrue(await main.start_job(2, "@target", "user", "spam"))
            self.assertIn(2, main.ACTIVE_JOBS)
            self.assertFalse(await main.start_job(2, "@target", "user", "spam"))
            release.set()
            await main.ACTIVE_JOBS[2]
        self.assertNotIn(2, main.ACTIVE_JOBS)

    async def test_web_attempt_budget_is_respected(self):
        pool = [f"http://192.0.2.{index}:8080" for index in range(1, 6)]
        with patch.object(web_report.proxies, "get_pool", AsyncMock(return_value=pool)), \
                patch.object(web_report, "_send_one", AsyncMock(return_value=(True, "ok"))):
            result = await web_report.run("@target", "spam", attempts=2)
        self.assertEqual(result["total"], 2)

    def test_private_message_monitor_coordinates(self):
        target = "https://t.me/c/987654/123"
        self.assertEqual(report.message_reference(target), ("-100987654", 123))
        self.assertEqual(monitor.message_of({"target": target}),
                         ("-100987654", 123))

    async def test_monitor_stores_stable_owner_id(self):
        client = SimpleNamespace(get_users=AsyncMock(return_value=SimpleNamespace(
            id=777, username="target", first_name="Target",
        )))

        class Session:
            async def __aenter__(self):
                return client

            async def __aexit__(self, *args):
                return False

        watcher = monitor.TargetMonitor(
            SimpleNamespace(names=lambda: ["one"]),
            self.root / "monitors.json", AsyncMock(), asyncio.Lock(),
        )
        with patch.object(watcher, "_named_session", return_value=Session()):
            entry = await watcher.watch(2, "@target", "user")
        self.assertEqual(entry["owner"], 777)
        self.assertEqual(entry["owner_username"], "target")
        self.assertEqual(entry["seen_by"], ["one"])

    async def test_monitor_treats_live_fecuker_username_as_alive(self):
        live = SimpleNamespace(id=777, username="fecuker",
                               is_deleted=False)
        client = SimpleNamespace(get_users=AsyncMock(return_value=live))
        watcher = monitor.TargetMonitor(
            SimpleNamespace(names=lambda: ["one"]),
            self.root / "monitors.json", AsyncMock(), asyncio.Lock(),
        )
        result = await watcher._probe_user(client, {
            "kind": "user", "owner": 777,
            "owner_username": "fecuker", "label": "@fecuker",
            "seen_by": ["one"],
        }, "one")
        self.assertIs(result, monitor.Verdict.ALIVE)

    async def test_monitor_canary_arms_on_live_fecuker(self):
        live = SimpleNamespace(id=777, username="fecuker", is_deleted=False)
        client = SimpleNamespace(get_users=AsyncMock(return_value=live))

        class Session:
            async def __aenter__(self):
                return client

            async def __aexit__(self, *args):
                return False

        watcher = monitor.TargetMonitor(
            SimpleNamespace(names=lambda: ["one"]),
            self.root / "monitors.json", AsyncMock(), asyncio.Lock(),
            "@fecuker",
        )
        with patch.object(watcher, "_named_session", return_value=Session()):
            self.assertTrue(await watcher._refresh_canary(force=True))
        client.get_users.assert_awaited_once_with("fecuker")
        self.assertTrue(watcher._canary_ok)

    async def test_monitor_unseen_session_cannot_vote_gone(self):
        deleted = SimpleNamespace(id=777, username=None, is_deleted=True)
        client = SimpleNamespace(get_users=AsyncMock(return_value=deleted))
        watcher = monitor.TargetMonitor(
            SimpleNamespace(names=lambda: ["one", "two"]),
            self.root / "monitors.json", AsyncMock(), asyncio.Lock(),
        )
        result = await watcher._probe_user(client, {
            "kind": "user", "owner": 777, "owner_username": "",
            "label": "target", "seen_by": ["one"],
        }, "two")
        self.assertIs(result, monitor.Verdict.UNKNOWN)

    async def test_monitor_live_vote_overrides_gone_votes(self):
        notify = AsyncMock()
        watcher = monitor.TargetMonitor(
            SimpleNamespace(names=lambda: ["one", "two", "three"]),
            self.root / "monitors.json", notify, asyncio.Lock(),
        )
        entry = {
            "chat_id": 2, "kind": "user", "target": "@fecuker",
            "owner": 777, "owner_username": "fecuker", "label": "@fecuker",
            "seen_by": ["one", "two", "three"], "gone_rounds": 1,
            "probe_status": "suspect",
        }
        watcher.items = [entry]

        class Session:
            async def __aenter__(self):
                return object()

            async def __aexit__(self, *args):
                return False

        async def verdict(_client, _entry, name):
            return (monitor.Verdict.ALIVE if name == "three"
                    else monitor.Verdict.GONE)

        with patch.object(watcher, "_refresh_canary", AsyncMock(return_value=True)), \
                patch.object(watcher, "_named_session", side_effect=lambda _name: Session()), \
                patch.object(watcher, "_safe_probe", side_effect=verdict):
            await watcher._sweep()
        notify.assert_not_awaited()
        self.assertEqual(entry["gone_rounds"], 0)
        self.assertEqual(entry["probe_status"], monitor.Verdict.ALIVE.value)

    async def test_monitor_needs_two_three_session_rounds(self):
        notify = AsyncMock()
        watcher = monitor.TargetMonitor(
            SimpleNamespace(names=lambda: ["one", "two", "three"]),
            self.root / "monitors.json", notify, asyncio.Lock(),
        )
        entry = {
            "chat_id": 2, "kind": "user", "target": "@gone",
            "owner": 777, "owner_username": "gone", "label": "@gone",
            "seen_by": ["one", "two", "three"], "gone_rounds": 0,
            "probe_status": monitor.Verdict.ALIVE.value,
        }
        watcher.items = [entry]

        class Session:
            async def __aenter__(self):
                return object()

            async def __aexit__(self, *args):
                return False

        with patch.object(watcher, "_refresh_canary", AsyncMock(return_value=True)), \
                patch.object(watcher, "_named_session", side_effect=lambda _name: Session()), \
                patch.object(watcher, "_safe_probe", AsyncMock(return_value=monitor.Verdict.GONE)):
            await watcher._sweep()
            notify.assert_not_awaited()
            self.assertEqual(entry["gone_rounds"], 1)
            await watcher._sweep()
        notify.assert_awaited_once_with(entry)
        self.assertEqual(watcher.items, [])

    def test_monitor_requires_three_confirmation_sessions(self):
        self.assertEqual(monitor.CONFIRM_SESSIONS, 3)
        self.assertEqual(monitor.CONFIRM_ROUNDS, 2)

    def test_monitor_resets_old_state_once(self):
        monitors = self.root / "monitors.json"
        monitors.write_text(json.dumps([{"target": "@stale", "chat_id": 2}]),
                            encoding="utf-8")
        version = self.root / "monitor_state_version.json"
        version.write_text(json.dumps({"version": "old"}), encoding="utf-8")
        watcher = monitor.TargetMonitor(
            SimpleNamespace(names=lambda: []), monitors, AsyncMock(), asyncio.Lock(),
        )
        self.assertEqual(watcher.items, [])
        self.assertEqual(json.loads(monitors.read_text(encoding="utf-8")), [])
        self.assertEqual(
            json.loads(version.read_text(encoding="utf-8"))["version"],
            monitor.MONITOR_STATE_VERSION,
        )
        monitors.write_text(json.dumps([{"target": "@fresh", "chat_id": 2}]),
                            encoding="utf-8")
        watcher2 = monitor.TargetMonitor(
            SimpleNamespace(names=lambda: []), monitors, AsyncMock(), asyncio.Lock(),
        )
        self.assertEqual(watcher2.items[0]["target"], "@fresh")

    def test_promo_retry_after_store_failure_credits_once(self):
        self.assertTrue(promos.create("ONEDAY", "days", 1))
        with patch.object(promos, "_save", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                promos.activate(2, "ONEDAY")
        first = subs.load()["2"]["until"]
        self.assertEqual(promos.activate(2, "ONEDAY")["status"], "days")
        self.assertEqual(subs.load()["2"]["until"], first)

    def test_referral_retry_after_store_failure_credits_once(self):
        for invited in range(100, 110):
            self.assertTrue(referrals.bind(invited, 2))
        activate = lambda uid, days, token, method="referral": \
            subs.extend_once(uid, days, token, method=method)
        with patch.object(referrals, "_save", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                referrals.collect_rewards(2, activate)
        first = subs.load()["2"]["until"]
        self.assertEqual(referrals.collect_rewards(2, activate), 1)
        self.assertEqual(subs.load()["2"]["until"], first)

    def test_corrupt_allowlist_fails_closed(self):
        guard.FILE.write_text("{broken", encoding="utf-8")
        with self.assertRaises(state_store.StateError):
            guard.protected("devarchrobot")

    async def test_unavailable_preview_cannot_be_confirmed(self):
        main.QUEUED.pop(2, None)
        preview = {"target": "@missing", "kind": "user", "status": "missing",
                   "title": "missing", "owner": "—"}
        send_menu = AsyncMock()
        with patch.object(report, "preview_target", AsyncMock(return_value=preview)), \
                patch.object(main.api, "send_menu", send_menu, create=True), \
                patch.object(guard, "protected", return_value=False):
            await main.queue_target_preview(2, 2, "user", "@missing")
        self.assertNotIn(2, main.QUEUED)
        self.assertEqual(send_menu.await_args.args[-1],
                         main.ui.PREVIEW_RETRY_BUTTONS)

    async def test_empty_session_pool_does_not_consume_cooldown(self):
        with patch.object(main.pool, "count", return_value=0), \
                patch.object(guard, "protected", return_value=False):
            await main._run_job(2, "@target", "user", "spam")
        self.assertEqual(cooldowns.left(2, "user"), 0)

    async def test_new_binding_is_protected_immediately(self):
        await main.bind_channel(-100123456, "primary")
        self.assertTrue(guard.protected("-100123456"))


if __name__ == "__main__":
    unittest.main()
