from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import uuid
from datetime import datetime

import src.config as cfg
import src.data_manager as dm
from src.receipt_scanner import (
    _guess_mime_type,
    is_daily_quota_error,
    is_rate_limit_error,
    is_service_unavailable_error,
    scan_receipt,
)

RATE_LIMIT_RETRY_WAIT_SECONDS = 20
RATE_LIMIT_MAX_RETRIES = 1
TRANSIENT_RETRY_WAIT_SECONDS = 10


class BulkReceiptManager:
    """Persistent background queue for bulk receipt scanning, exact-match auto-linking,
    and checkbox review approval."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._worker: threading.Thread | None = None
        self._state: dict | None = None

    def _queue_dir(self) -> str:
        path = cfg.RECEIPT_QUEUE_DIR
        os.makedirs(path, exist_ok=True)
        return path

    def _state_file(self) -> str:
        os.makedirs(os.path.dirname(cfg.BULK_SCAN_STATE_FILE), exist_ok=True)
        return cfg.BULK_SCAN_STATE_FILE

    def _default_state(self) -> dict:
        prefs = dm.get_scanner_preferences()
        return {
            "status": "idle",
            "engine": prefs["engine"],
            "gemini_model": prefs["gemini_model"],
            "fallback_to_ocr": prefs["fallback_to_ocr"],
            "replace_existing": False,
            "delay_seconds": 6,
            "message": "",
            "known_hashes": [],
            "items": [],
        }

    def _load_state_locked(self) -> dict:
        if self._state is not None:
            return self._state
        path = self._state_file()
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict) and isinstance(data.get("items"), list):
                    # Recover gracefully if server restarted mid-scan
                    had_queued = False
                    for item in data["items"]:
                        if item.get("status") == "scanning":
                            item["status"] = "queued"
                        if item.get("status") == "queued":
                            had_queued = True
                    if data.get("status") == "running":
                        data["status"] = "paused" if had_queued else "completed"
                        if had_queued:
                            data["message"] = "Paused after server restart — click Resume to continue."
                    self._state = data
                    return self._state
            except (OSError, ValueError):
                pass
        self._state = self._default_state()
        return self._state

    def _save_state_locked(self) -> None:
        state = self._load_state_locked()
        path = self._state_file()
        tmp_path = f"{path}.tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
        os.replace(tmp_path, path)

    def reset_cache(self) -> None:
        """Clear in-memory state cache (useful in tests when paths change)."""
        with self._lock:
            self._stop_event.set()
            self._state = None

    def _remove_queue_file(self, queue_filename: str) -> None:
        if not queue_filename:
            return
        full = os.path.join(self._queue_dir(), os.path.basename(queue_filename))
        if os.path.isfile(full):
            try:
                os.remove(full)
            except OSError:
                pass

    def _all_expense_categories(self) -> list[str]:
        cats = list(cfg.EXPENSE_CATEGORIES)
        df = dm.load_expenses()
        if not df.empty:
            for cat in df["category"].dropna().unique():
                c_str = str(cat).strip()
                if c_str and c_str not in cats:
                    cats.append(c_str)
        return cats

    @staticmethod
    def _sha256_file(path: str) -> str:
        h = hashlib.sha256()
        try:
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    h.update(chunk)
            return h.hexdigest()
        except OSError:
            return ""

    @staticmethod
    def _normalize_receipt_name_keys(filename: str) -> set[str]:
        """Return normalized lookup keys for a receipt filename (handling timestamp prefix & HEIC->JPG)."""
        base = os.path.basename(filename or "").strip()
        if not base:
            return set()
        # Strip leading YYYYMMDD_HHMMSS_ prefix used by save_receipt_file
        stripped = re.sub(r"^\d{8}_\d{6}_", "", base)
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", stripped).lower()
        keys = {safe}
        stem, ext = os.path.splitext(safe)
        if ext in (".heic", ".heif", ".jpg", ".jpeg"):
            keys.add(f"{stem}.jpg")
            keys.add(f"{stem}.jpeg")
        return keys

    def _collect_known_signatures(self, state: dict) -> tuple[set[str], set[str]]:
        """Collect SHA-256 hashes and normalized filenames of already-scanned/attached receipts."""
        known_hashes: set[str] = {
            str(h) for h in state.get("known_hashes", []) if isinstance(h, str) and h
        }
        known_names: set[str] = set()

        # 1. Existing items in queue (ignore skipped so user can re-upload a skipped item if desired)
        q_dir = self._queue_dir()
        for it in state.get("items", []):
            if it.get("status") == "skipped":
                continue
            if it.get("file_hash"):
                known_hashes.add(str(it["file_hash"]))
            elif it.get("queue_filename"):
                q_path = os.path.join(q_dir, os.path.basename(it["queue_filename"]))
                if os.path.isfile(q_path):
                    h = self._sha256_file(q_path)
                    if h:
                        it["file_hash"] = h
                        known_hashes.add(h)
            known_names.update(self._normalize_receipt_name_keys(it.get("original_filename", "")))

        # 2. Receipts already attached to logged expenses
        expenses_df = dm.load_expenses()
        if not expenses_df.empty and "receipt_filename" in expenses_df.columns:
            for rname in expenses_df["receipt_filename"].dropna().astype(str):
                rname = rname.strip()
                if not rname:
                    continue
                known_names.update(self._normalize_receipt_name_keys(rname))
                full_r = os.path.join(cfg.RECEIPTS_DIR, os.path.basename(rname))
                if os.path.isfile(full_r):
                    h = self._sha256_file(full_r)
                    if h:
                        known_hashes.add(h)

        return known_hashes, known_names

    def _record_known_hash(self, state: dict, file_hash: str) -> None:
        if not file_hash:
            return
        hashes = state.setdefault("known_hashes", [])
        if file_hash not in hashes:
            hashes.append(file_hash)
            # Keep list bounded so state file stays compact
            if len(hashes) > 5000:
                del hashes[: len(hashes) - 5000]

    def _split_pdf_if_multipage(
        self, dest_path: str, orig_name: str, q_dir: str
    ) -> list[tuple[str, str, str, str]]:
        """Split a multi-page PDF into single-page PDFs in q_dir.

        Returns a list of (item_id, page_orig_name, page_queue_filename, page_dest_path).
        If single-page or not splittable, returns an empty list so caller treats it as a single file.
        """
        if not orig_name.lower().endswith(".pdf"):
            return []
        try:
            from pypdf import PdfReader, PdfWriter

            reader = PdfReader(dest_path)
            num_pages = len(reader.pages)
            if num_pages <= 1:
                return []

            stem = os.path.splitext(orig_name)[0]
            pad = max(2, len(str(num_pages)))
            pages_out: list[tuple[str, str, str, str]] = []
            for page_idx, page in enumerate(reader.pages, start=1):
                page_orig_name = f"{stem}_p{page_idx:0{pad}d}.pdf"
                safe_page = re.sub(r"[^A-Za-z0-9._-]", "_", page_orig_name)
                page_item_id = uuid.uuid4().hex[:10]
                page_q_name = f"{page_item_id}_{safe_page}"
                page_dest = os.path.join(q_dir, page_q_name)

                writer = PdfWriter()
                writer.add_page(page)
                with open(page_dest, "wb") as out_f:
                    writer.write(out_f)

                pages_out.append((page_item_id, page_orig_name, page_q_name, page_dest))

            try:
                os.remove(dest_path)
            except OSError:
                pass
            return pages_out
        except Exception as exc:
            print(f"[BulkScan] Could not split PDF {orig_name}: {exc}", flush=True)
            return []

    def enqueue_files(
        self,
        file_storages: list,
        engine: str | None = None,
        fallback_to_ocr: bool | None = None,
        delay_seconds: int = 6,
        auto_start: bool = True,
        gemini_model: str | None = None,
        skip_duplicates: bool = True,
        split_multipage_pdf: bool = True,
        replace_existing: bool | None = None,
    ) -> tuple[int, int, int]:
        """Save uploaded files into the local queue and optionally start background scanning.

        Automatically splits multi-page PDFs (e.g., iPhone Files batch scans) into
        individual single-page PDFs when split_multipage_pdf=True.
        Returns (added_count, skipped_duplicate_count, split_page_count).
        """
        q_dir = self._queue_dir()
        added = 0
        skipped_dups = 0
        split_pages = 0
        with self._lock:
            state = self._load_state_locked()
            if engine in ("gemini", "local_ocr"):
                state["engine"] = engine
            if gemini_model and gemini_model in cfg.GEMINI_VISION_MODEL_IDS:
                state["gemini_model"] = gemini_model
            if fallback_to_ocr is not None:
                state["fallback_to_ocr"] = bool(fallback_to_ocr)
            if replace_existing is not None:
                state["replace_existing"] = bool(replace_existing)
            state["delay_seconds"] = max(0, min(60, int(delay_seconds)))

            known_hashes, known_names = (
                self._collect_known_signatures(state) if skip_duplicates else (set(), set())
            )

            for fs in file_storages:
                if not fs or not getattr(fs, "filename", ""):
                    continue
                orig_name = os.path.basename(fs.filename)
                safe_base = re.sub(r"[^A-Za-z0-9._-]", "_", orig_name)
                item_id = uuid.uuid4().hex[:10]
                queue_filename = f"{item_id}_{safe_base}"
                dest_path = os.path.join(q_dir, queue_filename)
                fs.save(dest_path)
                if not os.path.isfile(dest_path) or os.path.getsize(dest_path) == 0:
                    self._remove_queue_file(queue_filename)
                    continue

                candidates: list[tuple[str, str, str, str]] = []
                if split_multipage_pdf and orig_name.lower().endswith(".pdf"):
                    split_list = self._split_pdf_if_multipage(dest_path, orig_name, q_dir)
                    if split_list:
                        split_pages += len(split_list)
                        candidates = split_list

                if not candidates:
                    candidates = [(item_id, orig_name, queue_filename, dest_path)]

                for c_id, c_orig, c_qname, c_path in candidates:
                    file_hash = self._sha256_file(c_path)
                    name_keys = self._normalize_receipt_name_keys(c_orig)
                    if skip_duplicates and (
                        (file_hash and file_hash in known_hashes)
                        or bool(name_keys & known_names)
                    ):
                        self._remove_queue_file(c_qname)
                        skipped_dups += 1
                        continue

                    if file_hash:
                        known_hashes.add(file_hash)
                    known_names.update(name_keys)

                    state["items"].append(
                        {
                            "id": c_id,
                            "original_filename": c_orig,
                            "queue_filename": c_qname,
                            "file_hash": file_hash,
                            "status": "queued",
                            "scanned": {},
                            "matched_expenses": [],
                            "linked_expense": None,
                            "error": "",
                        }
                    )
                    added += 1

            if added > 0:
                total_queued = sum(1 for it in state["items"] if it["status"] == "queued")
                state["message"] = f"Queued {total_queued} receipt(s) for scanning..."
                self._save_state_locked()
                if auto_start:
                    self._start_worker_locked()
        return added, skipped_dups, split_pages

    def rescan_items(
        self,
        item_ids: list[str] | None = None,
        only_ocr_or_failed: bool = False,
        engine: str | None = None,
        fallback_to_ocr: bool | None = None,
        delay_seconds: int | None = None,
        gemini_model: str | None = None,
        replace_existing: bool | None = None,
    ) -> tuple[int, dict]:
        """Re-queue already uploaded Needs Review / Failed items for re-scanning without re-uploading."""
        wanted_ids = {str(i).strip() for i in (item_ids or []) if str(i).strip()}
        requeued = 0
        with self._lock:
            state = self._load_state_locked()
            if engine in ("gemini", "local_ocr"):
                state["engine"] = engine
            if gemini_model and gemini_model in cfg.GEMINI_VISION_MODEL_IDS:
                state["gemini_model"] = gemini_model
            if fallback_to_ocr is not None:
                state["fallback_to_ocr"] = bool(fallback_to_ocr)
            if replace_existing is not None:
                state["replace_existing"] = bool(replace_existing)
            if delay_seconds is not None:
                state["delay_seconds"] = max(0, min(60, int(delay_seconds)))

            q_dir = self._queue_dir()
            for item in state["items"]:
                if item.get("status") not in ("needs_review", "failed"):
                    continue
                if wanted_ids and item["id"] not in wanted_ids:
                    continue
                if only_ocr_or_failed:
                    sc_eng = (item.get("scanned") or {}).get("engine", "")
                    if item.get("status") != "failed" and sc_eng != "local_ocr":
                        continue

                q_name = item.get("queue_filename", "")
                if not q_name or not os.path.isfile(os.path.join(q_dir, os.path.basename(q_name))):
                    continue

                item["status"] = "queued"
                item["error"] = ""
                item["matched_expenses"] = []
                requeued += 1

            if requeued > 0:
                eng_label = (
                    state.get("gemini_model") or "Gemini AI"
                    if state.get("engine") == "gemini"
                    else "Local OCR"
                )
                state["message"] = f"Re-scanning {requeued} receipt(s) with {eng_label}..."
                self._save_state_locked()
                self._start_worker_locked()
        return requeued, self.get_status()

    def _start_worker_locked(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        state = self._load_state_locked()
        has_queued = any(it["status"] == "queued" for it in state["items"])
        if not has_queued:
            state["status"] = "completed" if state["items"] else "idle"
            self._save_state_locked()
            return
        self._stop_event.clear()
        state["status"] = "running"
        self._save_state_locked()
        self._worker = threading.Thread(target=self._run_worker, daemon=True)
        self._worker.start()

    def pause(self) -> dict:
        with self._lock:
            state = self._load_state_locked()
            self._stop_event.set()
            if state["status"] == "running":
                state["status"] = "paused"
                state["message"] = "Paused — click Resume whenever you're ready to continue."
                self._save_state_locked()
        return self.get_status()

    def resume(
        self,
        engine: str | None = None,
        fallback_to_ocr: bool | None = None,
        delay_seconds: int | None = None,
        gemini_model: str | None = None,
        replace_existing: bool | None = None,
    ) -> dict:
        with self._lock:
            state = self._load_state_locked()
            if engine in ("gemini", "local_ocr"):
                state["engine"] = engine
            if gemini_model and gemini_model in cfg.GEMINI_VISION_MODEL_IDS:
                state["gemini_model"] = gemini_model
            if fallback_to_ocr is not None:
                state["fallback_to_ocr"] = bool(fallback_to_ocr)
            if replace_existing is not None:
                state["replace_existing"] = bool(replace_existing)
            if delay_seconds is not None:
                state["delay_seconds"] = max(0, min(60, int(delay_seconds)))
            state["message"] = "Resuming bulk receipt scan..."
            self._save_state_locked()
            self._start_worker_locked()
        return self.get_status()

    def cancel_queued(self) -> dict:
        """Stop scanning and remove only unstarted queued items (keeps already-scanned review items)."""
        with self._lock:
            self._stop_event.set()
            state = self._load_state_locked()
            kept = []
            removed = 0
            for item in state["items"]:
                if item["status"] in ("queued", "scanning"):
                    self._remove_queue_file(item.get("queue_filename", ""))
                    removed += 1
                else:
                    kept.append(item)
            state["items"] = kept
            state["status"] = "completed" if kept else "idle"
            state["message"] = f"Cancelled {removed} queued receipt(s)." if removed else ""
            self._save_state_locked()
        return self.get_status()

    def clear_completed(self) -> dict:
        """Remove finished items (auto_linked, approved, skipped) from the queue display."""
        with self._lock:
            state = self._load_state_locked()
            remaining = []
            for item in state["items"]:
                if item["status"] in ("auto_linked", "approved", "skipped"):
                    self._remove_queue_file(item.get("queue_filename", ""))
                else:
                    remaining.append(item)
            state["items"] = remaining
            if not remaining and state["status"] != "running":
                state["status"] = "idle"
                state["message"] = ""
            self._save_state_locked()
        return self.get_status()

    def skip_item(self, item_id: str) -> bool:
        with self._lock:
            state = self._load_state_locked()
            for item in state["items"]:
                if item["id"] == item_id and item["status"] in ("needs_review", "failed", "queued"):
                    self._remove_queue_file(item.get("queue_filename", ""))
                    item["status"] = "skipped"
                    self._save_state_locked()
                    return True
        return False

    def get_queue_file_path(self, item_id: str) -> tuple[str, str] | None:
        with self._lock:
            state = self._load_state_locked()
            for item in state["items"]:
                if item["id"] == item_id:
                    q_name = item.get("queue_filename", "")
                    if q_name:
                        full = os.path.join(self._queue_dir(), os.path.basename(q_name))
                        if os.path.isfile(full):
                            return self._queue_dir(), os.path.basename(q_name)
        return None

    @staticmethod
    def _find_exact_auto_match(matches: list[dict]) -> dict | None:
        """Return a match ONLY if details match exactly:
        - Unique unattached expense on the exact same date (day_diff == 0)
        - Exact dollar-and-cent amount (already guaranteed by find_matching_unattached_expenses)
        - Matching category OR merchant/description token overlap
        """
        exact_day = [m for m in matches if m.get("day_diff") == 0]
        if len(exact_day) != 1:
            return None
        cand = exact_day[0]
        if cand.get("cat_match") or cand.get("token_overlap"):
            return cand
        return None

    def _scan_one_with_pacing(
        self,
        file_bytes: bytes,
        orig_name: str,
        categories: list[str],
        engine: str,
        fallback_to_ocr: bool,
        api_key: str,
        gemini_model: str | None = None,
    ) -> tuple[dict | None, str | None]:
        """Run scan with rate-limit retry/pause logic.

        Returns (result_dict, pause_reason).
        If pause_reason is not None, the worker should pause and leave the item queued.
        """
        if engine == "local_ocr":
            return scan_receipt(file_bytes, orig_name, categories, api_key="", engine="local_ocr", fallback_to_ocr=True), None

        if not api_key:
            if fallback_to_ocr:
                res = scan_receipt(file_bytes, orig_name, categories, api_key="", engine="local_ocr", fallback_to_ocr=True)
                res["warning"] = "No Gemini API key configured; used Local OCR."
                return res, None
            return None, "Gemini AI is selected, but no Gemini API key is configured. Add a key or switch to Local OCR."

        mime = _guess_mime_type(orig_name)
        rate_retries = 0
        transient_retries = 0
        while True:
            try:
                # Call Gemini directly (fallback_to_ocr=False) so we control retries & live UI status
                res = scan_receipt(
                    file_bytes,
                    orig_name,
                    categories,
                    api_key=api_key,
                    engine="gemini",
                    fallback_to_ocr=False,
                    model=gemini_model,
                )
                return res, None
            except Exception as exc:
                print(f"[BulkScan] Gemini error on {orig_name}: {exc}", flush=True)
                if is_rate_limit_error(exc):
                    if is_daily_quota_error(exc):
                        if fallback_to_ocr:
                            try:
                                fb = scan_receipt(file_bytes, orig_name, categories, api_key="", engine="local_ocr")
                                fb["warning"] = "Gemini daily quota reached; fell back to Local OCR."
                                fb["_quota_exhausted"] = True
                                return fb, None
                            except Exception:
                                pass
                        return (
                            None,
                            "Gemini daily quota reached — paused cleanly. Switch models, click Resume tomorrow, or use Local OCR.",
                        )
                    if rate_retries < RATE_LIMIT_MAX_RETRIES:
                        rate_retries += 1
                        with self._lock:
                            state = self._load_state_locked()
                            state["message"] = (
                                f"Gemini rate limit (429) on {orig_name} — waiting "
                                f"{RATE_LIMIT_RETRY_WAIT_SECONDS}s before retry..."
                            )
                            self._save_state_locked()
                        if self._stop_event.wait(RATE_LIMIT_RETRY_WAIT_SECONDS):
                            return None, "Paused by user."
                        continue
                    if fallback_to_ocr:
                        try:
                            fb = scan_receipt(file_bytes, orig_name, categories, api_key="", engine="local_ocr")
                            fb["warning"] = "Gemini rate/quota limit hit; fell back to Local OCR."
                            fb["_quota_exhausted"] = True
                            return fb, None
                        except Exception:
                            pass
                    return (
                        None,
                        "Gemini rate/quota limit reached — paused cleanly. Switch models or click Resume later.",
                    )

                if is_service_unavailable_error(exc) and transient_retries < 1:
                    transient_retries += 1
                    with self._lock:
                        state = self._load_state_locked()
                        state["message"] = (
                            f"Gemini busy (503) on {orig_name} — waiting "
                            f"{TRANSIENT_RETRY_WAIT_SECONDS}s before retry..."
                        )
                        self._save_state_locked()
                    if self._stop_event.wait(TRANSIENT_RETRY_WAIT_SECONDS):
                        return None, "Paused by user."
                    continue

                # Non-rate-limit error (including timeout or repeated 503)
                if fallback_to_ocr:
                    try:
                        fb = scan_receipt(file_bytes, orig_name, categories, api_key="", engine="local_ocr")
                        fb["warning"] = f"Gemini unavailable ({exc}); fell back to Local OCR."
                        return fb, None
                    except Exception:
                        pass
                raise

    def _run_worker(self) -> None:
        first_gemini_call = True
        consecutive_quota_hits = 0
        while not self._stop_event.is_set():
            with self._lock:
                state = self._load_state_locked()
                next_item = next((it for it in state["items"] if it["status"] == "queued"), None)
                if next_item is None:
                    state["status"] = "completed"
                    state["message"] = "Bulk scan complete! Review any remaining items below."
                    self._save_state_locked()
                    return

                engine = state.get("engine", "local_ocr")
                gemini_model = state.get("gemini_model") or dm.get_scanner_preferences()["gemini_model"]
                fallback_to_ocr = bool(state.get("fallback_to_ocr", True))
                replace_existing = bool(state.get("replace_existing", False))
                delay_seconds = int(state.get("delay_seconds", 6))
                total_items = len(state["items"])
                done_so_far = sum(1 for it in state["items"] if it["status"] != "queued")

                next_item["status"] = "scanning"
                state["message"] = f"Scanning {done_so_far + 1} of {total_items}: {next_item['original_filename']}..."
                self._save_state_locked()

                item_id = next_item["id"]
                orig_name = next_item["original_filename"]
                queue_filename = next_item["queue_filename"]

            # Pace Gemini calls gently to respect free-tier RPM
            if engine == "gemini" and not first_gemini_call and delay_seconds > 0:
                if self._stop_event.wait(delay_seconds):
                    with self._lock:
                        state = self._load_state_locked()
                        for it in state["items"]:
                            if it["id"] == item_id and it["status"] == "scanning":
                                it["status"] = "queued"
                        if state["status"] == "running":
                            state["status"] = "paused"
                        self._save_state_locked()
                    return

            if engine == "gemini":
                first_gemini_call = False

            full_path = os.path.join(self._queue_dir(), os.path.basename(queue_filename))
            if not os.path.isfile(full_path):
                with self._lock:
                    state = self._load_state_locked()
                    for it in state["items"]:
                        if it["id"] == item_id:
                            it["status"] = "failed"
                            it["error"] = "Queued file was missing on disk."
                    self._save_state_locked()
                continue

            try:
                with open(full_path, "rb") as f:
                    file_bytes = f.read()
                categories = self._all_expense_categories()
                api_key, _ = dm.get_gemini_api_key()
                result, pause_reason = self._scan_one_with_pacing(
                    file_bytes=file_bytes,
                    orig_name=orig_name,
                    categories=categories,
                    engine=engine,
                    fallback_to_ocr=fallback_to_ocr,
                    api_key=api_key,
                    gemini_model=gemini_model,
                )

                if pause_reason is not None:
                    with self._lock:
                        state = self._load_state_locked()
                        for it in state["items"]:
                            if it["id"] == item_id:
                                it["status"] = "queued"
                        state["status"] = "paused"
                        state["message"] = pause_reason
                        self._save_state_locked()
                    return

                assert result is not None
                if result.pop("_quota_exhausted", False):
                    consecutive_quota_hits += 1
                    if consecutive_quota_hits >= 2 and engine == "gemini" and fallback_to_ocr:
                        with self._lock:
                            state = self._load_state_locked()
                            state["engine"] = "local_ocr"
                            state["message"] = "Gemini free quota reached — continuing remaining receipts with Local OCR..."
                            self._save_state_locked()
                else:
                    consecutive_quota_hits = 0

                matches = dm.find_matching_unattached_expenses(
                    amount=result.get("amount"),
                    date_str=result.get("date", ""),
                    description=result.get("description", ""),
                    category=result.get("category", ""),
                    include_attached=replace_existing,
                )
                exact_match = self._find_exact_auto_match(matches)

                with self._lock:
                    state = self._load_state_locked()
                    target = next((it for it in state["items"] if it["id"] == item_id), None)
                    if target is None:
                        continue
                    target["scanned"] = {
                        "date": result.get("date", ""),
                        "amount": result.get("amount"),
                        "description": result.get("description", ""),
                        "category": result.get("category", ""),
                        "engine": result.get("engine", engine),
                        "model": result.get("model", ""),
                        "warning": result.get("warning", ""),
                    }
                    target["error"] = ""

                    if exact_match is not None:
                        saved_name = dm.save_receipt_from_path(full_path, orig_name)
                        linked = dm.attach_receipt_to_expense(
                            exact_match["id"],
                            saved_name,
                            remove_old_file=bool(exact_match.get("has_receipt")),
                        )
                        if linked is not None:
                            self._record_known_hash(state, target.get("file_hash", ""))
                            self._remove_queue_file(queue_filename)
                            target["status"] = "auto_linked"
                            target["linked_expense"] = linked
                            target["matched_expenses"] = []
                        else:
                            target["status"] = "needs_review"
                            target["matched_expenses"] = matches
                    else:
                        target["status"] = "needs_review"
                        target["matched_expenses"] = matches

                    self._save_state_locked()

            except Exception as exc:
                with self._lock:
                    state = self._load_state_locked()
                    target = next((it for it in state["items"] if it["id"] == item_id), None)
                    if target is not None:
                        target["status"] = "needs_review"
                        target["error"] = str(exc)
                        target["scanned"] = target.get("scanned") or {
                            "date": "",
                            "amount": None,
                            "description": "",
                            "category": "",
                            "engine": engine,
                            "warning": "",
                        }
                    self._save_state_locked()

    def approve_items(self, decisions: list[dict]) -> dict:
        """Apply checkbox-approved review decisions (link to existing expense, add new, or skip)."""
        linked_count = 0
        added_count = 0
        skipped_count = 0
        errors: list[str] = []

        # Process 'link' before 'add' so existing row indices stay stable
        order = {"link": 0, "add": 1, "skip": 2}
        sorted_decisions = sorted(decisions, key=lambda d: order.get(str(d.get("action", "")), 9))

        with self._lock:
            state = self._load_state_locked()
            items_by_id = {it["id"]: it for it in state["items"]}

            for dec in sorted_decisions:
                item_id = str(dec.get("item_id", "")).strip()
                action = str(dec.get("action", "")).strip().lower()
                item = items_by_id.get(item_id)
                if not item or item["status"] not in ("needs_review", "failed"):
                    continue

                q_name = item.get("queue_filename", "")
                orig_name = item.get("original_filename", q_name)
                full_path = os.path.join(self._queue_dir(), os.path.basename(q_name)) if q_name else ""

                if action == "skip":
                    self._remove_queue_file(q_name)
                    item["status"] = "skipped"
                    skipped_count += 1
                    continue

                if action == "link":
                    try:
                        exp_id = int(dec.get("expense_id"))
                    except (ValueError, TypeError):
                        errors.append(f"{orig_name}: invalid expense selection.")
                        continue
                    saved_name = dm.save_receipt_from_path(full_path, orig_name)
                    linked = dm.attach_receipt_to_expense(exp_id, saved_name, remove_old_file=True)
                    if linked is None:
                        errors.append(f"{orig_name}: target expense no longer exists.")
                        continue
                    self._record_known_hash(state, item.get("file_hash", ""))
                    self._remove_queue_file(q_name)
                    item["status"] = "approved"
                    item["linked_expense"] = linked
                    item["error"] = ""
                    linked_count += 1
                    continue

                if action == "add":
                    date_str = str(dec.get("date") or "").strip() or datetime.now().strftime("%Y-%m-%d")
                    category = str(dec.get("category") or "").strip() or "Equipment"
                    description = str(dec.get("description") or "").strip()
                    try:
                        amount = round(float(dec.get("amount")), 2)
                        if amount <= 0:
                            raise ValueError()
                    except (ValueError, TypeError):
                        errors.append(f"{orig_name}: please enter a valid positive amount before adding.")
                        continue
                    if not description:
                        errors.append(f"{orig_name}: please enter a description before adding.")
                        continue

                    saved_name = dm.save_receipt_from_path(full_path, orig_name)
                    dm.add_expense(
                        category=category,
                        description=description,
                        amount=amount,
                        date_str=date_str,
                        receipt_filename=saved_name,
                    )
                    self._record_known_hash(state, item.get("file_hash", ""))
                    self._remove_queue_file(q_name)
                    item["status"] = "approved"
                    item["error"] = ""
                    added_count += 1

            self._save_state_locked()

        return {
            "linked": linked_count,
            "added": added_count,
            "skipped": skipped_count,
            "errors": errors,
        }

    def get_status(self, refresh_matches: bool = True) -> dict:
        with self._lock:
            state = self._load_state_locked()
            counts = {
                "total": len(state["items"]),
                "queued": 0,
                "scanning": 0,
                "auto_linked": 0,
                "needs_review": 0,
                "approved": 0,
                "skipped": 0,
                "failed": 0,
            }
            items_out = []
            for item in state["items"]:
                st = item.get("status", "queued")
                if st in counts:
                    counts[st] += 1

                item_copy = dict(item)
                if refresh_matches and st == "needs_review":
                    sc = item.get("scanned") or {}
                    fresh_matches = dm.find_matching_unattached_expenses(
                        amount=sc.get("amount"),
                        date_str=sc.get("date", ""),
                        description=sc.get("description", ""),
                        category=sc.get("category", ""),
                        include_attached=bool(state.get("replace_existing", False)),
                    )
                    item_copy["matched_expenses"] = fresh_matches
                items_out.append(item_copy)

            processed = counts["auto_linked"] + counts["needs_review"] + counts["approved"] + counts["skipped"] + counts["failed"]
            return {
                "status": state.get("status", "idle"),
                "engine": state.get("engine", "local_ocr"),
                "gemini_model": state.get("gemini_model") or dm.get_scanner_preferences()["gemini_model"],
                "fallback_to_ocr": bool(state.get("fallback_to_ocr", True)),
                "replace_existing": bool(state.get("replace_existing", False)),
                "delay_seconds": int(state.get("delay_seconds", 6)),
                "message": state.get("message", ""),
                "counts": counts,
                "processed": processed,
                "items": items_out,
            }


bulk_scanner = BulkReceiptManager()
