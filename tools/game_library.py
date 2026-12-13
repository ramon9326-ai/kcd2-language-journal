"""Offline KCD2 Localization PAK dialogue & character library indexer and query layer."""
from __future__ import annotations

import json
import sqlite3
import zipfile
from pathlib import Path

from journal_store import VOICE_LANG_FOLDERS, JournalStore, get_voice_pack_status

_KNOWN_SPEAKERS: tuple[tuple[str, str], ...] = (
    ("henry", "Генри (Henry)"),
    ("jindrich", "Генри (Jindřich)"),
    ("ptacek", "Ян Птачек (Hans Capon)"),
    ("hans", "Ян Птачек (Hans Capon)"),
    ("capon", "Ян Птачек (Hans Capon)"),
    ("zizka", "Ян Жижка (Jan Žižka)"),
    ("radzig", "Радциг Кобыла (Radzig)"),
    ("kobyla", "Радциг Кобыла (Radzig)"),
    ("godwin", "Отец Богута (Godwin)"),
    ("bohuta", "Отец Богута (Godwin)"),
    ("katherine", "Катерина (Katherine)"),
    ("katerina", "Катерина (Katherine)"),
    ("theresa", "Тереза (Theresa)"),
    ("tereza", "Тереза (Theresa)"),
    ("hanush", "Пан Гануш (Hanush)"),
    ("hanus", "Пан Гануш (Hanush)"),
    ("bergow", "Отто фон Бергов (Bergow)"),
    ("otto", "Отто фон Бергов (Bergow)"),
    ("markvart", "Маркварт фон Аулиц (Markvart)"),
    ("aulitz", "Маркварт фон Аулиц (Markvart)"),
    ("jobst", "Маркграф Йост (Jobst)"),
    ("rosa", "Роза Рутхард (Rosa)"),
    ("dry_devil", "Сухой Чёрт (Dry Devil)"),
    ("hynek", "Сухой Чёрт (Hynek)"),
    ("sam", "Сэмюэл (Samuel)"),
    ("bozena", "Божена (Božena)"),
    ("pavlena", "Павлена (Pavlena)"),
    ("mutt", "Барбос (Mutt)"),
    ("voivode", "Воевода (Voivode)"),
)


def _infer_speaker_label(stem: str, scene: str) -> str:
    low = stem.casefold()
    # 1. Explicit speaker name in key (e.g. uvod_henry_proc_..., ..._ptacek_...)
    tokens = set(low.replace("__", "_").split("_"))
    for key, label in _KNOWN_SPEAKERS:
        if key in tokens or f"_{key}_" in low:
            return label
    # 2. Voice prefix before '__' or 4-char CryEngine voice tag
    if "_" in low:
        prefix = low.split("_", 1)[0]
        if len(prefix) == 4 and prefix.isalnum():
            rest = low.split("_", 1)[1]
            head = rest.split("__", 1)[0].split("_", 1)[0]
            if head and len(head) > 2:
                return f"{head.capitalize()} [{prefix}]"
            return f"Голос [{prefix}]"
    scene_tail = scene.rsplit("/", 1)[-1] if scene else "Прочее"
    return scene_tail.replace("_", " ").capitalize()


def _dialog_id(rel_ogg: str) -> str:
    """Dialogue/topic tag from the voice file name.

    KCD2 voice files are named ``<voice>_<partner>_<speaker>_<words>_<hash>.ogg``;
    the second token (``ptac``, ``ruth``, ``roza``...) identifies the conversation
    tree both the player and the NPC lines belong to. Cutscenes start with ``cin__``.
    """
    stem = rel_ogg.rsplit("/", 1)[-1]
    if stem.lower().endswith(".ogg"):
        stem = stem[:-4]
    parts = stem.split("_")
    if parts[0].casefold() == "cin":
        return "cin"
    if len(parts) > 2 and len(parts[0]) == 4 and parts[1]:
        return parts[1].casefold()
    return "misc"


def _init_library_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS library_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS library_lines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scene TEXT NOT NULL,
            speaker TEXT NOT NULL,
            text_key TEXT NOT NULL,
            rel_ogg TEXT NOT NULL,
            text_ru TEXT NOT NULL DEFAULT '',
            text_cs TEXT NOT NULL DEFAULT '',
            text_en TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_lib_scene ON library_lines(scene);
        CREATE INDEX IF NOT EXISTS idx_lib_speaker ON library_lines(speaker);
        CREATE INDEX IF NOT EXISTS idx_lib_key ON library_lines(text_key);
        """
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(library_lines)").fetchall()}
    if "dialog" not in cols:
        conn.execute("ALTER TABLE library_lines ADD COLUMN dialog TEXT NOT NULL DEFAULT ''")
        conn.executemany(
            "UPDATE library_lines SET dialog=? WHERE id=?",
            [(_dialog_id(r[1]), r[0]) for r in conn.execute("SELECT id, rel_ogg FROM library_lines").fetchall()],
        )
        conn.commit()
    conn.execute("CREATE INDEX IF NOT EXISTS idx_lib_scene_dialog ON library_lines(scene, dialog)")


def get_library_stats(db_path: Path) -> dict:
    if not db_path.is_file():
        return {"indexed": False, "lines": 0, "scenes": 0, "speakers": 0, "game_dir": ""}
    try:
        conn = sqlite3.connect(str(db_path))
        _init_library_schema(conn)
        lines = int(conn.execute("SELECT COUNT(*) FROM library_lines").fetchone()[0])
        scenes = int(conn.execute("SELECT COUNT(DISTINCT scene) FROM library_lines").fetchone()[0])
        speakers = int(conn.execute("SELECT COUNT(DISTINCT speaker) FROM library_lines").fetchone()[0])
        meta_row = conn.execute("SELECT value FROM library_meta WHERE key='game_dir'").fetchone()
        conn.close()
        return {
            "indexed": lines > 0,
            "lines": lines,
            "scenes": scenes,
            "speakers": speakers,
            "game_dir": meta_row[0] if meta_row else "",
        }
    except sqlite3.Error:
        return {"indexed": False, "lines": 0, "scenes": 0, "speakers": 0, "game_dir": ""}


def build_library_index(
    game_dir: Path,
    db_path: Path,
    progress_cb=None,
) -> dict:
    """Scan installed Localization/*-part*.pak and *_xml.pak into a fast local SQLite index."""
    loc_dir = Path(game_dir) / "Localization"
    if not loc_dir.is_dir():
        raise FileNotFoundError(f"Папка Localization не найдена: {loc_dir}")

    vp_status = get_voice_pack_status(game_dir)
    installed_langs = [lc for lc, info in vp_status.items() if info.get("installed")]
    if not installed_langs:
        raise FileNotFoundError("В игре не найдены установленные голосовые PAK-архивы.")

    primary_code = "en" if "en" in installed_langs else ("english" if "english" in installed_langs else installed_langs[0])
    primary_stem = VOICE_LANG_FOLDERS.get(primary_code, primary_code)
    paks = sorted(loc_dir.glob(f"{primary_stem}-part*.pak"))
    if not paks:
        raise FileNotFoundError(f"Не найдены архивы {primary_stem}-part*.pak в {loc_dir}")

    if progress_cb:
        progress_cb(10, f"Загрузка текстов (RU / CS / EN)...")

    xml_ru = JournalStore._get_xml_dialog_index(loc_dir, "Russian")
    xml_cs = JournalStore._get_xml_dialog_index(loc_dir, "Czech")
    xml_en = JournalStore._get_xml_dialog_index(loc_dir, "English")

    def _lookup_text(xml_map: dict[str, list[str]], candidates: tuple[str, ...]) -> str:
        for k in candidates:
            vals = xml_map.get(k)
            if vals:
                return vals[0].replace("<br/>", " ").replace("<br>", " ").strip()
        return ""

    rows_to_insert: list[tuple[str, str, str, str, str, str, str]] = []
    seen_ogg: set[str] = set()
    total_paks = len(paks)

    for idx, pak_path in enumerate(paks):
        if progress_cb:
            pct = 20 + int((idx / max(1, total_paks)) * 65)
            progress_cb(pct, f"Чтение {pak_path.name} ({idx + 1}/{total_paks})...")
        with zipfile.ZipFile(pak_path) as zf:
            for name in zf.namelist():
                low = name.casefold()
                if not low.endswith(".ogg") or not low.startswith("dialog/"):
                    continue
                if low in seen_ogg:
                    continue
                seen_ogg.add(low)

                rel_ogg = f"Localization/{name}"
                inner = name[len("dialog/"):]
                if "/" in inner:
                    scene, fname = inner.rsplit("/", 1)
                else:
                    scene, fname = "misc", inner
                stem = fname[:-4]

                cand_keys: tuple[str, ...]
                if "_" in stem and len(stem.split("_", 1)[0]) == 4:
                    cand_keys = (stem, stem.split("_", 1)[1])
                else:
                    cand_keys = (stem,)

                t_ru = _lookup_text(xml_ru, cand_keys)
                t_cs = _lookup_text(xml_cs, cand_keys)
                t_en = _lookup_text(xml_en, cand_keys)
                if not (t_ru or t_cs or t_en):
                    continue

                text_key = cand_keys[-1] if cand_keys[-1] in (xml_en or xml_ru or xml_cs) else cand_keys[0]
                speaker = _infer_speaker_label(stem, scene)
                rows_to_insert.append((scene, speaker, text_key, rel_ogg, t_ru, t_cs, t_en))

    if progress_cb:
        progress_cb(90, f"Сохранение индекса ({len(rows_to_insert)} реплик)...")

    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        _init_library_schema(conn)
        conn.execute("DELETE FROM library_lines")
        conn.executemany(
            "INSERT INTO library_lines(scene, speaker, text_key, rel_ogg, text_ru, text_cs, text_en, dialog) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [r + (_dialog_id(r[3]),) for r in rows_to_insert],
        )
        conn.execute(
            "INSERT OR REPLACE INTO library_meta(key, value) VALUES ('game_dir', ?)",
            (str(Path(game_dir).resolve()),),
        )
        conn.execute(
            "INSERT OR REPLACE INTO library_meta(key, value) VALUES ('installed_langs', ?)",
            (json.dumps(installed_langs),),
        )
        conn.commit()
    finally:
        conn.close()

    if progress_cb:
        progress_cb(100, "Готово!")
    return get_library_stats(db_path)


def query_library_groups(
    db_path: Path,
    mode: str = "scenes",
    search: str = "",
    limit: int = 4000,
) -> list[tuple[str, int]]:
    """Return [(group_name, line_count), ...] for 'scenes' or 'speakers'.

    In 'scenes' mode a group is ``"<scene>|<dialog>"`` (one conversation tree of a scene).
    """
    if not db_path.is_file():
        return []
    conn = sqlite3.connect(str(db_path))
    try:
        _init_library_schema(conn)
        q = search.strip()
        like = f"%{q}%"
        if mode == "speakers":
            if q:
                rows = conn.execute(
                    "SELECT speaker, COUNT(*) AS cnt FROM library_lines WHERE speaker LIKE ? "
                    "GROUP BY speaker ORDER BY cnt DESC, speaker ASC LIMIT ?",
                    (like, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT speaker, COUNT(*) AS cnt FROM library_lines "
                    "GROUP BY speaker ORDER BY cnt DESC, speaker ASC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [(str(r[0]), int(r[1])) for r in rows]
        if q:
            rows = conn.execute(
                "SELECT scene, dialog, COUNT(*) AS cnt FROM library_lines "
                "WHERE scene LIKE ? OR dialog LIKE ? GROUP BY scene, dialog "
                "ORDER BY cnt DESC, scene ASC, dialog ASC LIMIT ?",
                (like, like, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT scene, dialog, COUNT(*) AS cnt FROM library_lines "
                "GROUP BY scene, dialog ORDER BY cnt DESC, scene ASC, dialog ASC LIMIT ?",
                (limit,),
            ).fetchall()
        return [(f"{r[0]}|{r[1]}", int(r[2])) for r in rows]
    finally:
        conn.close()


def query_library_lines(
    db_path: Path,
    *,
    scene: str | None = None,
    speaker: str | None = None,
    search: str = "",
    limit: int = 5000,
) -> list[dict]:
    """Return dialogue lines matching scene[|dialog]/speaker/text search."""
    if not db_path.is_file():
        return []
    where: list[str] = []
    params: list[object] = []
    if scene is not None:
        if "|" in scene:
            scene, dialog = scene.rsplit("|", 1)
            where.append("dialog = ?")
            params.append(dialog)
        where.append("scene = ?")
        params.append(scene)
    if speaker is not None:
        where.append("speaker = ?")
        params.append(speaker)
    if search.strip():
        like = f"%{search.strip()}%"
        where.append("(text_ru LIKE ? OR text_cs LIKE ? OR text_en LIKE ? OR text_key LIKE ? OR speaker LIKE ?)")
        params.extend([like, like, like, like, like])
    sql = "SELECT id, scene, speaker, text_key, rel_ogg, text_ru, text_cs, text_en FROM library_lines"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY scene ASC, (speaker LIKE '%Henry%') DESC, speaker ASC, text_key ASC, id ASC LIMIT ?"
    params.append(limit)

    conn = sqlite3.connect(str(db_path))
    try:
        _init_library_schema(conn)
        rows = conn.execute(sql, params).fetchall()
        return [
            {
                "id": int(r[0]),
                "scene": r[1],
                "speaker": r[2],
                "text_key": r[3],
                "rel_ogg": r[4],
                "text_ru": r[5],
                "text_cs": r[6],
                "text_en": r[7],
            }
            for r in rows
        ]
    finally:
        conn.close()
