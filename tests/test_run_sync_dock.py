# -*- coding: utf-8 -*-
"""16688 / 链动小铺纳入 run_sync.py 多轨定时守护、状态持久化、锁隔离与工作台健康监控离线单测。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import types
import unittest
from pathlib import Path
from typing import Any, Optional
from unittest.mock import patch

from fastapi.testclient import TestClient

import settings as app_settings
from core.config_loader import (
    invalidate_config_cache,
    load_config_dict,
    save_supply_source_credentials,
)
from core.runtime_io import CrossProcessFileLock
from supply.adapters import build_default_registry
from supply.dock_common import (
    SUPPORTED_DOCK_PLATFORMS,
    get_dock_sync_lock_path,
    normalize_dock_status,
    persist_dock_source_status,
)
from supply.faka_16688 import Faka16688SourceAdapter, run_faka_16688_task, sync_faka_16688_square
from supply.ldxp_square import LdxpSourceSquareAdapter, run_ldxp_task, sync_ldxp_square
from supply.runner import generate_markdown_report
from supply.schema import FetchStatus, RunSummary, SourceStatusRecord
from workbench.app import create_workbench_app


class _MemorySupplyStore:
    """最小内存 SupplyStore 替身：验证源状态保存、告警计算、报告与工作台 /stats。"""

    def __init__(self) -> None:
        self.statuses: dict[str, SourceStatusRecord] = {}
        self.active_counts: dict[str, int] = {}
        self.runs: list[RunSummary] = []

    def ping(self) -> None:
        pass

    def ensure_indexes(self) -> None:
        pass

    def close(self) -> None:
        pass

    def save_source_status(self, record: SourceStatusRecord) -> None:
        self.statuses[record.source_id] = record

    def list_source_statuses(self) -> list[SourceStatusRecord]:
        return sorted(self.statuses.values(), key=lambda r: (r.section, r.source_id))

    def count_active_offers(self, source_id: str) -> int:
        return int(self.active_counts.get(source_id, 0))

    def get_offer_stats(self, source_id: Optional[str] = None) -> dict[str, Any]:
        total = sum(self.active_counts.values())
        return {
            "total_active": total,
            "total_all": total,
            "by_source": [],
            "by_category": [],
            "by_zone": [],
        }

    def list_recent_runs(self, *, limit: int = 20) -> list[RunSummary]:
        return list(self.runs)[:limit]


class TestRunSyncDockIntegration(unittest.TestCase):
    def test_settings_dock_config_and_partition_invariant(self) -> None:
        self.assertTrue(hasattr(app_settings, "AUTO_DOCK_SYNC_ENABLED"))
        self.assertIsInstance(app_settings.AUTO_DOCK_SYNC_ENABLED, bool)
        self.assertEqual(set(app_settings.AUTO_DOCK_SYNC_PLATFORMS), {"faka_16688", "ldxp"})
        self.assertGreaterEqual(int(app_settings.AUTO_DOCK_SYNC_INTERVAL_MINUTES), 1)
        self.assertGreaterEqual(float(app_settings.AUTO_DOCK_SYNC_SKIP_RECENT_MINUTES), 0.0)
        self.assertGreaterEqual(float(app_settings.AUTO_DOCK_SYNC_REQUEST_INTERVAL_SECONDS), 0.15)
        self.assertIsInstance(app_settings.AUTO_DOCK_SYNC_INCLUDE_SHOP_DISCOVERY, bool)
        self.assertFalse(bool(app_settings.AUTO_DOCK_SYNC_AUTO_APPLY_AGENT))

        reg = build_default_registry()
        all_ids = {a.meta.source_id for a in reg.all_adapters()}
        self.assertEqual(len(all_ids), 298)
        self.assertEqual(len(app_settings.ENABLED_SOURCES), 76)
        self.assertEqual(len(app_settings.PAUSED_SOURCES), 40)
        self.assertEqual(len(app_settings.EXCLUDED_SOURCES), 182)
        self.assertEqual(
            set(app_settings.ENABLED_SOURCES)
            | set(app_settings.PAUSED_SOURCES)
            | set(app_settings.EXCLUDED_SOURCES),
            all_ids,
        )
        self.assertIn("faka_16688", app_settings.EXCLUDED_SOURCES)
        self.assertIn("ldxp", app_settings.EXCLUDED_SOURCES)

    def test_concurrent_save_supply_source_credentials_zero_loss(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg_file = Path(tmp) / "config.local.json"
            with patch.dict(os.environ, {"VIRTUAL_SHOP_CONFIG_FILE": str(cfg_file)}):
                invalidate_config_cache()
                errors: list[Exception] = []

                def _writer(sid: str, count: int) -> None:
                    try:
                        for i in range(count):
                            save_supply_source_credentials(
                                sid,
                                {"token": f"{sid}_tok_{i}", "cookie": f"{sid}_ck_{i}"},
                            )
                    except Exception as exc:
                        errors.append(exc)

                t1 = threading.Thread(target=_writer, args=("faka_16688", 15))
                t2 = threading.Thread(target=_writer, args=("ldxp", 15))
                t1.start()
                t2.start()
                t1.join(timeout=10.0)
                t2.join(timeout=10.0)

                self.assertEqual(errors, [])
                loaded = load_config_dict()
                sources = loaded.get("supply", {}).get("sources", {})
                self.assertEqual(sources["faka_16688"]["token"], "faka_16688_tok_14")
                self.assertEqual(sources["ldxp"]["token"], "ldxp_tok_14")
                invalidate_config_cache()

    def test_cross_process_lock_cross_thread_acquire_and_release(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = Path(tmp) / ".dock_cross_thread.lock"
            lock1 = CrossProcessFileLock(lock_path, blocking=False)
            self.assertTrue(lock1.acquire())

            lock2 = CrossProcessFileLock(lock_path, blocking=False)
            self.assertFalse(lock2.acquire())

            def _release_in_bg() -> None:
                lock1.release()

            t = threading.Thread(target=_release_in_bg)
            t.start()
            t.join(timeout=5.0)

            lock3 = CrossProcessFileLock(lock_path, blocking=False)
            self.assertTrue(lock3.acquire())
            lock3.release()

    def test_persist_dock_source_status_all_states_and_early_fail(self) -> None:
        self.assertEqual(normalize_dock_status("profile_missing"), FetchStatus.AUTH_REQUIRED)
        self.assertEqual(normalize_dock_status("browser_busy"), FetchStatus.ERROR)
        self.assertEqual(normalize_dock_status("unknown_xyz"), FetchStatus.ERROR)
        self.assertEqual(get_dock_sync_lock_path("faka_16688").name, ".supply_dock_faka_16688.lock")
        with self.assertRaises(ValueError):
            get_dock_sync_lock_path("invalid_plat")

        store = _MemorySupplyStore()
        store.active_counts["faka_16688"] = 3077

        # 1. Normal OK run
        rec_ok = persist_dock_source_status(
            store,
            platform="faka_16688",
            meta=Faka16688SourceAdapter.meta,
            result={
                "ok": True,
                "status": "ok",
                "offers_upserted": 100,
                "merchants_square_total": 680,
                "merchants_processed": 60,
                "merchants_total": 60,
                "merchants_recent_skipped": 0,
                "merchants_failed": 0,
                "finished_at": "2026-12-10T01:00:00+00:00",
                "duration_ms": 1200,
            },
            method="faka_16688_square_sync",
            is_complete_snapshot=True,
        )
        assert rec_ok is not None
        self.assertEqual(rec_ok.status, FetchStatus.OK)
        self.assertEqual(rec_ok.consecutive_failures, 0)
        self.assertEqual(rec_ok.last_success_at, "2026-12-10T01:00:00+00:00")
        self.assertEqual(rec_ok.anomalies, [])

        # 2. Cooldown skip (0 offers_upserted because all merchants were skipped within 30 min)
        rec_cool = persist_dock_source_status(
            store,
            platform="faka_16688",
            meta=Faka16688SourceAdapter.meta,
            result={
                "ok": True,
                "status": "ok",
                "offers_upserted": 0,
                "merchants_recent_skipped": 60,
                "merchants_processed": 0,
                "merchants_total": 0,
                "finished_at": "2026-12-10T01:10:00+00:00",
                "duration_ms": 500,
            },
            method="faka_16688_square_sync",
            is_complete_snapshot=True,
        )
        assert rec_cool is not None
        self.assertIsNone(rec_cool.delta_count)
        self.assertEqual(rec_cool.anomalies, [])
        self.assertEqual(rec_cool.consecutive_failures, 0)

        # 3. Healthy partial vs stopped partial
        rec_part_ok = persist_dock_source_status(
            store,
            platform="faka_16688",
            meta=Faka16688SourceAdapter.meta,
            result={
                "ok": True,
                "status": "partial",
                "offers_upserted": 80,
                "merchants_failed": 2,
                "recent_errors": ["m1: timeout"],
                "stopped": False,
                "finished_at": "2026-12-10T01:20:00+00:00",
            },
            method="faka_16688_square_sync",
        )
        assert rec_part_ok is not None
        self.assertEqual(rec_part_ok.consecutive_failures, 0)
        self.assertEqual(rec_part_ok.anomalies, [])

        rec_part_stop = persist_dock_source_status(
            store,
            platform="faka_16688",
            meta=Faka16688SourceAdapter.meta,
            result={
                "ok": False,
                "status": "partial",
                "offers_upserted": 10,
                "stopped": True,
                "finished_at": "2026-12-10T01:25:00+00:00",
            },
            method="faka_16688_square_sync",
        )
        assert rec_part_stop is not None
        self.assertEqual(rec_part_stop.consecutive_failures, 1)
        self.assertTrue(rec_part_stop.anomalies)

        # 4. Early auth_required & challenge_blocked preserve last_success_at and increment failures
        rec_auth = persist_dock_source_status(
            store,
            platform="faka_16688",
            meta=Faka16688SourceAdapter.meta,
            result={
                "ok": False,
                "status": "profile_missing",
                "error": "未初始化会话",
                "finished_at": "2026-12-10T01:30:00+00:00",
            },
            method="faka_16688_square_sync",
        )
        assert rec_auth is not None
        self.assertEqual(rec_auth.status, FetchStatus.AUTH_REQUIRED)
        self.assertEqual(rec_auth.consecutive_failures, 2)
        self.assertEqual(rec_auth.last_success_at, "2026-12-10T01:20:00+00:00")
        self.assertIn("run_16688.py --mode login", rec_auth.requirements_to_unblock)

        rec_chal = persist_dock_source_status(
            store,
            platform="faka_16688",
            meta=Faka16688SourceAdapter.meta,
            result={
                "ok": False,
                "status": "challenge_blocked",
                "error": "HTTP 403 WAF",
                "finished_at": "2026-12-10T01:35:00+00:00",
            },
            method="faka_16688_square_sync",
        )
        assert rec_chal is not None
        self.assertEqual(rec_chal.status, FetchStatus.CHALLENGE_BLOCKED)
        self.assertEqual(rec_chal.consecutive_failures, 3)
        self.assertTrue(rec_chal.anomalies)

        # 5. Early auth failure in sync_faka_16688_square & sync_ldxp_square persists to store
        with tempfile.TemporaryDirectory() as tmp:
            res_16688 = sync_faka_16688_square(
                store,  # type: ignore[arg-type]
                {"profile_dir": str(Path(tmp) / "missing_16688")},
                auto_headless_auth=False,
            )
            self.assertEqual(res_16688["status"], "auth_required")
            self.assertEqual(store.statuses["faka_16688"].status, FetchStatus.AUTH_REQUIRED)

            with patch.dict(os.environ, {"VIRTUAL_SHOP_CONFIG_FILE": str(Path(tmp) / "empty.json")}):
                invalidate_config_cache()
                res_ldxp = sync_ldxp_square(
                    store,  # type: ignore[arg-type]
                    {"profile_dir": str(Path(tmp) / "missing_ldxp")},
                    auto_headless_auth=False,
                )
                invalidate_config_cache()
            self.assertEqual(res_ldxp["status"], "auth_required")
            self.assertEqual(store.statuses["ldxp"].status, FetchStatus.AUTH_REQUIRED)
            self.assertIn("run_ldxp.py", store.statuses["ldxp"].requirements_to_unblock)

    def test_run_once_dock_sync_locks_precedence_and_logging(self) -> None:
        import run_sync

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cfg_file = tmp_dir / "config.local.json"
            cfg_file.write_text(
                json.dumps(
                    {
                        "supply": {
                            "sources": {
                                "faka_16688": {
                                    "token": "tok_16688",
                                    "skip_recent_minutes": "45",
                                    "request_interval_seconds": "0.6",
                                },
                                "ldxp": {
                                    "token": "tok_ldxp",
                                },
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            lock_map = {
                "faka_16688": tmp_dir / ".dock_16688.lock",
                "ldxp": tmp_dir / ".dock_ldxp.lock",
            }
            fake_store = _MemorySupplyStore()
            calls: list[tuple[str, dict[str, Any]]] = []

            def fake_sync_16688(store: Any, cfg: Any, **kwargs: Any) -> dict[str, Any]:
                calls.append(("faka_16688", {"cfg": dict(cfg or {}), **kwargs}))
                return {
                    "ok": True,
                    "status": "ok",
                    "offers_upserted": 12,
                    "merchants_square_total": 5,
                    "merchants_total": 3,
                    "merchants_processed": 3,
                    "duration_ms": 100,
                }

            def fake_sync_ldxp(store: Any, cfg: Any, **kwargs: Any) -> dict[str, Any]:
                calls.append(("ldxp", {"cfg": dict(cfg or {}), **kwargs}))
                return {
                    "ok": True,
                    "status": "ok",
                    "offers_upserted": 8,
                    "merchants_square_total": 4,
                    "merchants_total": 2,
                    "merchants_processed": 2,
                    "duration_ms": 80,
                }

            with (
                patch.dict(os.environ, {"VIRTUAL_SHOP_CONFIG_FILE": str(cfg_file), "VIRTUAL_SHOP_LOG_DIR": "-"}),
                patch.object(run_sync, "_DOCK_LOCK_PATHS", lock_map),
                patch.object(run_sync, "DEFAULT_LOG_DIR", tmp_dir),
                patch.object(run_sync, "SupplyStore", lambda: fake_store),
                patch.object(run_sync, "sync_faka_16688_square", fake_sync_16688),
                patch.object(run_sync, "sync_ldxp_square", fake_sync_ldxp),
                patch.object(run_sync, "sync_supply_to_catalog", lambda: {"canonical_items": 20}),
                patch.object(run_sync, "_update_markdown_report_safe", lambda s: None),
            ):
                invalidate_config_cache()
                # Hold 16688 lock -> 16688 skips, ldxp still runs independently
                held_16688 = CrossProcessFileLock(lock_map["faka_16688"], blocking=False)
                with held_16688:
                    r_16688_busy = run_sync.run_once_dock_sync("faka_16688", trigger="test")
                    r_ldxp_ok = run_sync.run_once_dock_sync("ldxp", trigger="test")

                self.assertTrue(r_16688_busy["skipped"])
                self.assertEqual(r_16688_busy["status"], "skipped_busy")
                self.assertFalse(r_ldxp_ok["skipped"])
                self.assertEqual(r_ldxp_ok["offers_upserted"], 8)
                self.assertEqual(calls[-1][1]["skip_recent_minutes"], float(app_settings.AUTO_DOCK_SYNC_SKIP_RECENT_MINUTES))

                # Config precedence: local config (45 / 0.6) overrides settings, explicit arg (10) overrides local config
                r_cfg = run_sync.run_once_dock_sync("faka_16688", trigger="test")
                self.assertEqual(calls[-1][1]["skip_recent_minutes"], 45.0)
                self.assertEqual(calls[-1][1]["request_interval_seconds"], 0.6)
                self.assertEqual(r_cfg["catalog_items"], 20)

                run_sync.run_once_dock_sync("faka_16688", trigger="test", skip_recent_minutes=10.0)
                self.assertEqual(calls[-1][1]["skip_recent_minutes"], 10.0)
                # Diskless mode must not write supply_dock_runs.jsonl
                self.assertFalse((tmp_dir / "supply_dock_runs.jsonl").exists())
                invalidate_config_cache()

            # Non-diskless mode writes supply_sync.log & supply_dock_runs.jsonl into tmp_dir
            log_dir = tmp_dir / "logs_on_disk"
            log_dir.mkdir(parents=True, exist_ok=True)
            with (
                patch.dict(os.environ, {"VIRTUAL_SHOP_CONFIG_FILE": str(cfg_file), "VIRTUAL_SHOP_LOG_DIR": str(log_dir)}),
                patch.object(run_sync, "_DOCK_LOCK_PATHS", lock_map),
                patch.object(run_sync, "DEFAULT_LOG_DIR", log_dir),
                patch.object(run_sync, "SupplyStore", lambda: fake_store),
                patch.object(run_sync, "sync_faka_16688_square", fake_sync_16688),
                patch.object(run_sync, "sync_supply_to_catalog", lambda: {"canonical_items": 5}),
                patch.object(run_sync, "_update_markdown_report_safe", lambda s: None),
            ):
                invalidate_config_cache()
                run_sync.run_once_dock_sync("faka_16688", trigger="disk_test")
                self.assertTrue((log_dir / "supply_dock_runs.jsonl").exists())
                self.assertTrue((log_dir / "supply_sync.log").exists())
                jsonl_lines = (log_dir / "supply_dock_runs.jsonl").read_text(encoding="utf-8").strip().splitlines()
                self.assertEqual(len(jsonl_lines), 1)
                row = json.loads(jsonl_lines[0])
                self.assertEqual(row["platform"], "faka_16688")
                self.assertEqual(row["offers_upserted"], 12)
                invalidate_config_cache()
                import logging

                lg = logging.getLogger("virtual_shop.supply.sync")
                for h in list(lg.handlers):
                    h.close()
                    lg.removeHandler(h)

    def test_run_sync_cli_modes_and_task_locks(self) -> None:
        import run_sync

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            dock_calls: list[str] = []
            sync_calls: list[bool] = []
            report_calls: list[int] = []

            def fake_dock(plat: str, **kwargs: Any) -> dict[str, Any]:
                dock_calls.append(plat)
                return {"platform": plat, "ok": True, "status": "ok", "skipped": False, "offers_upserted": 3}

            def fake_sync(*, update_report: bool = True) -> dict[str, Any]:
                sync_calls.append(update_report)
                return {
                    "run_id": "r1",
                    "sources": 1,
                    "fetched": 5,
                    "upserted": 5,
                    "status": {"ok": 1},
                    "anomalies": [],
                    "failed_count": 0,
                    "skipped": False,
                }

            with (
                patch.dict(os.environ, {"VIRTUAL_SHOP_LOG_DIR": "-"}),
                patch.object(run_sync, "run_once_dock_sync", fake_dock),
                patch.object(run_sync, "run_once_sync", fake_sync),
                patch.object(run_sync, "SupplyStore", lambda: _MemorySupplyStore()),
                patch.object(run_sync, "_update_markdown_report_safe", lambda s: report_calls.append(1)),
            ):
                # --dock-only
                dock_calls.clear()
                with patch.object(sys, "argv", ["run_sync.py", "--dock-only"]):
                    self.assertEqual(run_sync.main(), 0)
                self.assertEqual(set(dock_calls), set(SUPPORTED_DOCK_PLATFORMS))

                # --once runs both regular sync and dock platforms
                dock_calls.clear()
                sync_calls.clear()
                report_calls.clear()
                with patch.object(sys, "argv", ["run_sync.py", "--once", "--skip-classify"]):
                    self.assertEqual(run_sync.main(), 0)
                self.assertEqual(sync_calls, [False])
                self.assertEqual(set(dock_calls), set(SUPPORTED_DOCK_PLATFORMS))
                self.assertEqual(len(report_calls), 1)

                # --once --skip-dock skips dock platforms
                dock_calls.clear()
                sync_calls.clear()
                with patch.object(sys, "argv", ["run_sync.py", "--once", "--skip-dock", "--skip-classify"]):
                    self.assertEqual(run_sync.main(), 0)
                self.assertEqual(sync_calls, [False])
                self.assertEqual(dock_calls, [])

                # Daemon mode spawns regular + 16688 + ldxp + classify loops and exits cleanly on KeyboardInterrupt
                dock_calls.clear()
                sync_calls.clear()
                classify_triggers: list[str] = []
                done_ev = threading.Event()

                def fake_dock_daemon(plat: str, **kwargs: Any) -> dict[str, Any]:
                    dock_calls.append(plat)
                    if len(dock_calls) >= 2 and len(sync_calls) >= 1:
                        done_ev.set()
                    return {"platform": plat, "ok": True, "status": "ok", "skipped": False, "offers_upserted": 4}

                def fake_sync_daemon(*, update_report: bool = True) -> dict[str, Any]:
                    sync_calls.append(update_report)
                    if len(dock_calls) >= 2 and len(sync_calls) >= 1:
                        done_ev.set()
                    return {
                        "run_id": "d1",
                        "sources": 1,
                        "fetched": 5,
                        "upserted": 5,
                        "status": {"ok": 1},
                        "anomalies": [],
                        "failed_count": 0,
                        "skipped": False,
                    }

                def fake_classify(*, trigger: str = "manual", **kwargs: Any) -> dict[str, Any]:
                    classify_triggers.append(trigger)
                    return {"status": "ok", "offers_updated": 0, "skipped": False}

                def fake_sleep(_sec: float) -> None:
                    done_ev.wait(timeout=3.0)
                    raise KeyboardInterrupt()

                with (
                    patch.object(run_sync, "run_once_dock_sync", fake_dock_daemon),
                    patch.object(run_sync, "run_once_sync", fake_sync_daemon),
                    patch.object(run_sync, "run_once_classify", fake_classify),
                    patch.object(run_sync.app_settings, "AUTO_CLASSIFY_ENABLED", True),
                    patch.object(run_sync.time, "sleep", fake_sleep),
                    patch.object(sys, "argv", ["run_sync.py"]),
                ):
                    self.assertEqual(run_sync.main(), 0)
                self.assertEqual(sync_calls, [True])
                self.assertEqual(set(dock_calls), set(SUPPORTED_DOCK_PLATFORMS))
                self.assertIn("startup", classify_triggers)

            # run_faka_16688_task & run_ldxp_task skip cleanly when dock lock is held
            lock_16688 = tmp_dir / ".supply_dock_faka_16688.lock"
            lock_ldxp = tmp_dir / ".supply_dock_ldxp.lock"
            with (
                patch("supply.faka_16688.get_dock_sync_lock_path", lambda p: lock_16688),
                patch("supply.ldxp_square.get_dock_sync_lock_path", lambda p: lock_ldxp),
            ):
                with CrossProcessFileLock(lock_16688, blocking=False):
                    self.assertEqual(run_faka_16688_task(mode="pull", dry_run=False), 0)
                with CrossProcessFileLock(lock_ldxp, blocking=False):
                    self.assertEqual(run_ldxp_task(mode="pull", dry_run=False), 0)

    def test_workbench_stats_and_markdown_report_dock_visibility(self) -> None:
        store = _MemorySupplyStore()
        store.active_counts = {"openprice": 100, "faka_16688": 3077, "ldxp": 6325}
        store.statuses["openprice"] = SourceStatusRecord(
            source_id="openprice",
            display_name="OpenPrice",
            section=1,
            section_name="S1",
            homepage="https://openprice.club",
            monetization_mode="radar_reference",
            compliance_zone="isolated_grey",
            default_enabled=True,
            enabled_effective=True,
            requires_proxy=False,
            requires_auth=False,
            status=FetchStatus.OK,
            fetched_count=100,
            active_db_count=100,
            fetched_at="2026-12-10T01:00:00+00:00",
        )
        # Cooldown skip on 16688: OK + is_complete_snapshot=True + active_db_count>0 + no anomalies -> NOT failed
        persist_dock_source_status(
            store,
            platform="faka_16688",
            meta=Faka16688SourceAdapter.meta,
            result={
                "ok": True,
                "status": "ok",
                "offers_upserted": 0,
                "merchants_recent_skipped": 680,
                "finished_at": "2026-12-10T01:00:00+00:00",
            },
            method="faka_16688_square_sync",
            is_complete_snapshot=True,
        )
        # Auth failure on ldxp -> explicitly counted as failed
        persist_dock_source_status(
            store,
            platform="ldxp",
            meta=LdxpSourceSquareAdapter.meta,
            result={
                "ok": False,
                "status": "auth_required",
                "error": "Token expired",
                "finished_at": "2026-12-10T01:00:00+00:00",
            },
            method="ldxp_square_sync",
        )

        # 1. Markdown report checks
        with tempfile.TemporaryDirectory() as tmp:
            rep_path = Path(tmp) / "REPORT.md"
            reg = build_default_registry()
            generate_markdown_report(
                store,  # type: ignore[arg-type]
                reg,
                rep_path,
                enabled_sources=["openprice", "faka_16688", "ldxp"],
            )
            md = rep_path.read_text(encoding="utf-8")
            sec3 = md.split("## 三、未成功拉取 / 异常拦截源头排查清单")[1].split("## 四、")[0]
            self.assertNotIn("`faka_16688`", sec3)
            self.assertIn("`ldxp`", sec3)
            self.assertIn("Token expired", sec3)

        # 2. Workbench /stats checks
        mock_settings = types.SimpleNamespace(
            SITE_TITLE="TestShop",
            PUBLISH_MODE="monetized_only",
            HOST="127.0.0.1",
            PORT=8888,
            ENABLED_SOURCES=["openprice"],
            AUTO_DOCK_SYNC_ENABLED=True,
            AUTO_DOCK_SYNC_PLATFORMS=["faka_16688", "ldxp"],
            SHOP_LISTINGS=[],
        )
        app = create_workbench_app(supply_store=store, settings_module=mock_settings)
        client = TestClient(app)
        resp = client.get("/stats")
        self.assertEqual(resp.status_code, 200)
        self.assertIn("faka_16688", resp.text)
        self.assertIn("ldxp", resp.text)
        self.assertIn("全部 (3)", resp.text)
        self.assertIn("仅看未成功 / 异常 (1)", resp.text)
        self.assertIn("正常出货 ok+partial (2)", resp.text)

    def test_workbench_sync_endpoint_respects_external_dock_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = Path(tmp) / ".supply_dock_faka_16688.lock"
            cfg_file = Path(tmp) / "cfg.json"
            cfg_file.write_text(
                json.dumps({"supply": {"sources": {"faka_16688": {"token": "tok_test"}}}}),
                encoding="utf-8",
            )
            mock_settings = types.SimpleNamespace(
                SITE_TITLE="TestShop",
                PUBLISH_MODE="monetized_only",
                HOST="127.0.0.1",
                PORT=8888,
                ENABLED_SOURCES=[],
                SHOP_LISTINGS=[],
            )
            fake_store = _MemorySupplyStore()
            with (
                patch.dict(os.environ, {"VIRTUAL_SHOP_CONFIG_FILE": str(cfg_file)}),
                patch("workbench.app.SupplyStore", lambda: fake_store),
                patch("workbench.app.ItemStore", lambda: None),
                patch("workbench.app.TelemetryStore", lambda: None),
                patch("workbench.app.get_dock_sync_lock_path", lambda p: lock_path),
            ):
                invalidate_config_cache()
                app = create_workbench_app(settings_module=mock_settings)
                client = TestClient(app)
                with CrossProcessFileLock(lock_path, blocking=False):
                    r = client.post("/api/ldxp-square/sync?platform=faka_16688", json={})
                self.assertEqual(r.status_code, 200)
                data = r.json()
                self.assertFalse(data["started"])
                self.assertEqual(data["status"], "running")
                self.assertIn("run_sync.py", data["message"])
                invalidate_config_cache()

    def test_run_once_sync_real_lock_and_busy_skip(self) -> None:
        import run_sync
        from supply.schema import RunSummary

        with tempfile.TemporaryDirectory() as tmp:
            sync_lock = Path(tmp) / ".supply_sync.lock"
            fake_store = _MemorySupplyStore()
            fake_summary = RunSummary(
                run_id="sync_lock_test",
                started_at="2026-12-10T00:00:00+00:00",
                finished_at="2026-12-10T00:00:01+00:00",
                duration_ms=100,
                dry_run=False,
                total_selected=1,
                counts_by_status={"ok": 1},
                total_fetched_offers=5,
                total_upserted_offers=5,
                source_ids=["openprice"],
                anomalies=[],
            )
            with (
                patch.dict(os.environ, {"VIRTUAL_SHOP_LOG_DIR": "-"}),
                patch.object(run_sync, "_SYNC_LOCK_PATH", sync_lock),
                patch.object(run_sync, "SupplyStore", lambda: fake_store),
                patch.object(run_sync, "build_default_registry", lambda: object()),
                patch.object(run_sync, "run_ingestion", lambda *a, **kw: (fake_summary, [])),
                patch.object(run_sync, "sync_supply_to_catalog", lambda: {"canonical_items": 3}),
            ):
                res_ok = run_sync.run_once_sync(update_report=False)
                self.assertFalse(res_ok["skipped"])
                self.assertEqual(res_ok["run_id"], "sync_lock_test")
                self.assertEqual(res_ok["catalog_items"], 3)

                with CrossProcessFileLock(sync_lock, blocking=False):
                    res_busy = run_sync.run_once_sync(update_report=False)
                self.assertTrue(res_busy["skipped"])
                self.assertEqual(res_busy["reason"], "sync_already_running")

    def test_dock_schedule_jitter_and_quiet_hours(self) -> None:
        from datetime import datetime
        import random
        import run_sync

        self.assertEqual(int(app_settings.AUTO_DOCK_SYNC_INTERVAL_MINUTES), 180)
        self.assertEqual(app_settings.AUTO_DOCK_SYNC_QUIET_HOURS, (2, 7))

        # 1. 白天 14:00 + 3 小时 ±10% 抖动 -> 正常落在 162~198 分钟内，不触发静默跳过
        w_day, note_day = run_sync.compute_next_dock_wait_seconds(
            180 * 60,
            jitter_ratio=0.10,
            quiet_hours=(2, 7),
            now_dt=datetime(2027, 1, 2, 14, 0, 0),
            rng=random.Random(42),
        )
        self.assertGreaterEqual(w_day, 162 * 60)
        self.assertLessEqual(w_day, 198 * 60)
        self.assertNotIn("深夜静默", note_day)

        # 2. 凌晨 00:30 + 3 小时 -> 原定 03:30 落入 (2, 7) 静默窗，自动顺延到 07:00~07:03
        w_night, note_night = run_sync.compute_next_dock_wait_seconds(
            180 * 60,
            jitter_ratio=0.10,
            quiet_hours=(2, 7),
            now_dt=datetime(2027, 1, 2, 0, 30, 0),
            rng=random.Random(42),
        )
        self.assertGreaterEqual(w_night, 6.5 * 3600)
        self.assertLessEqual(w_night, 6.5 * 3600 + 200)
        self.assertIn("深夜静默", note_night)

        # 3. 关闭静默窗口 (None) -> 00:30 照常 3 小时左右触发
        w_24h, note_24h = run_sync.compute_next_dock_wait_seconds(
            180 * 60,
            jitter_ratio=0.10,
            quiet_hours=None,
            now_dt=datetime(2027, 1, 2, 0, 30, 0),
            rng=random.Random(42),
        )
        self.assertLessEqual(w_24h, 198 * 60)
        self.assertNotIn("深夜静默", note_24h)


if __name__ == "__main__":
    unittest.main()
