"""阶段0 · 0.7 PoC：Zotero 只读导入可行性验证（不写回 Zotero、不接触真实用户库）。

真实情况：
- 本机常见路径未发现 zotero.sqlite，也未发现 Zotero 桌面端安装；
- 环境变量里没有 ZOTERO_* / PYZOTERO_* 键（本脚本只记录键名是否设置，不读取/不输出值）；
- 因此分三层验证，并在结果里逐项标明「真实/模拟」：
  1) 真实本地只读探测：检测 zotero.sqlite；尝试本机 Zotero local API（预期拒绝连接）；
  2) 离线模拟 A：合成 zotero.sqlite + 只读 SQL 查询（标 SYNTHETIC，不代表真实库 schema 全貌）；
  3) 离线模拟 B：pyzotero 只读方法 + httpx2.MockTransport + 合成 API JSON（0 真实外网调用）。
  另加 1 次**不带任何 Key**的外部连通性探测（GET api.zotero.org/users/0/items），只记录状态/异常。

不做任何写操作：不调用 pyzotero 的写方法；只读 SQL 连接设 mode=ro + PRAGMA query_only=ON。
"""

from __future__ import annotations

import importlib.metadata
import json
import os
import re
import shutil
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx2
import pyzotero
from pyzotero import Zotero

HERE = Path(__file__).resolve().parent
RESULTS_DIR = HERE / "results"
RESULTS_DIR.mkdir(exist_ok=True)
FIXTURE = HERE / "fixtures" / "zotero_sample_fixture.json"
CALL_LOG = {
    "local_zotero_api_attempts": 0,
    "external_network_attempts": 0,
    "external_network_with_api_key": 0,
    "llm_calls": 0,
    "real_zotero_library_connections": 0,
}


def local_zotero_candidates() -> list[Path]:
    home = Path.home()
    cands = [
        home / "Zotero" / "zotero.sqlite",
        home / "Documents" / "Zotero" / "zotero.sqlite",
        Path(os.environ.get("APPDATA", home / "AppData" / "Roaming")) / "Zotero" / "zotero.sqlite",
        Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local")) / "Zotero" / "zotero.sqlite",
        home / ".zotero" / "zotero" / "zotero.sqlite",
    ]
    seen: list[Path] = []
    for p in cands:
        if p not in seen:
            seen.append(p)
    return seen


def detect_environment() -> dict[str, Any]:
    paths = [{"path": str(p), "exists": p.exists()} for p in local_zotero_candidates()]
    zotero_install = {
        "which_zotero": shutil.which("zotero"),
        "program_files_zotero": Path(r"C:\Program Files\Zotero").exists(),
        "program_files_x86_zotero": Path(r"C:\Program Files (x86)\Zotero").exists(),
    }
    env_names = [
        "ZOTERO_API_KEY",
        "ZOTERO_LIBRARY_ID",
        "ZOTERO_LIBRARY_TYPE",
        "ZOTERO_LOCAL",
        "PYZOTERO_LOCAL_API_KEY",
        "PYZOTERO_LOCAL_SERVER_ID",
    ]
    # 只记录是否设置，绝不读取/输出值
    env_presence = {name: bool(os.environ.get(name)) for name in env_names}
    return {
        "local_db_candidates": paths,
        "any_local_db_found": any(x["exists"] for x in paths),
        "zotero_desktop_install": zotero_install,
        "env_keys_presence_only": env_presence,
        "note": "只检查键名是否存在；未读取/输出任何值，结果中不含 Key",
    }


def probe_local_api() -> dict[str, Any]:
    """真实尝试本机 Zotero local API（127.0.0.1:23119）；没有 Zotero 运行时预期连接失败。"""
    zot = Zotero(library_id="0", library_type="user", local=True)
    CALL_LOG["local_zotero_api_attempts"] += 1
    out: dict[str, Any] = {
        "kind": "REAL_LOCAL_ATTEMPT",
        "endpoint": "http://127.0.0.1:23119/api/users/0/items",
        "success": False,
    }
    try:
        result = zot.items(limit=1)
        out["success"] = True
        out["result_count"] = len(result) if isinstance(result, list) else None
    except Exception as exc:  # noqa: BLE001
        out["error_type"] = type(exc).__name__
        out["error"] = str(exc)[:300]
    return out


def probe_external_unauth() -> dict[str, Any]:
    """1 次不带 Key 的外部 GET：验证 api.zotero.org 可达性/未授权错误形态。"""
    client = httpx2.Client(timeout=httpx2.Timeout(8.0, connect=5.0))
    zot = Zotero(library_id="0", library_type="user", client=client)  # 明确不传 api_key
    CALL_LOG["external_network_attempts"] += 1
    out: dict[str, Any] = {
        "kind": "REAL_EXTERNAL_UNAUTHENTICATED_PROBE",
        "method": "GET",
        "intended_url": "https://api.zotero.org/users/0/items",
        "api_key_sent": False,
        "success": False,
    }
    try:
        result = zot.items(limit=1)
        out["success"] = True
        out["result_type"] = type(result).__name__
    except Exception as exc:  # noqa: BLE001
        out["error_type"] = type(exc).__name__
        out["error"] = str(exc)[:400]
    finally:
        req = getattr(zot, "request", None)
        if req is not None:
            out["response_status"] = req.status_code
            out["actual_url"] = str(req.url)
        client.close()
    return out


# ---------------- 离线模拟 A：合成 zotero.sqlite + 只读 SQL ----------------

def build_synthetic_zotero_sqlite(db_path: Path, fixture: dict[str, Any]) -> None:
    """用公开 Zotero schema 的最小子集构造合成库（仅用于验证只读查询路径）。"""
    con = sqlite3.connect(db_path)
    cur = con.cursor()
    cur.executescript(
        """
        CREATE TABLE itemTypes (itemTypeID INTEGER PRIMARY KEY, typeName TEXT NOT NULL);
        CREATE TABLE items (
            itemID INTEGER PRIMARY KEY, itemTypeID INTEGER NOT NULL, key TEXT NOT NULL,
            dateAdded TEXT, dateModified TEXT, version INTEGER, synced INTEGER
        );
        CREATE TABLE fields (fieldID INTEGER PRIMARY KEY, fieldName TEXT NOT NULL);
        CREATE TABLE itemDataValues (valueID INTEGER PRIMARY KEY, value TEXT);
        CREATE TABLE itemData (itemID INTEGER, fieldID INTEGER, valueID INTEGER, PRIMARY KEY (itemID, fieldID));
        CREATE TABLE creators (creatorID INTEGER PRIMARY KEY, firstName TEXT, lastName TEXT, fieldMode INTEGER);
        CREATE TABLE creatorTypes (creatorTypeID INTEGER PRIMARY KEY, creatorType TEXT NOT NULL);
        CREATE TABLE itemCreators (itemID INTEGER, creatorID INTEGER, creatorTypeID INTEGER, orderIndex INTEGER);
        CREATE TABLE collections (
            collectionID INTEGER PRIMARY KEY, collectionName TEXT NOT NULL, key TEXT NOT NULL,
            parentCollectionID INTEGER, clientDateModified TEXT, version INTEGER, synced INTEGER
        );
        CREATE TABLE collectionItems (collectionID INTEGER, itemID INTEGER, orderIndex INTEGER, PRIMARY KEY (collectionID, itemID));
        CREATE TABLE itemAttachments (
            itemID INTEGER PRIMARY KEY, parentItemID INTEGER, linkMode INTEGER, contentType TEXT, path TEXT, syncState INTEGER
        );
        CREATE TABLE deletedItems (itemID INTEGER PRIMARY KEY, dateDeleted TEXT);
        """
    )
    type_names = ["journalArticle", "book", "attachment"]
    type_ids = {name: i + 1 for i, name in enumerate(type_names)}
    cur.executemany("INSERT INTO itemTypes(itemTypeID, typeName) VALUES (?, ?)", [(i, n) for n, i in type_ids.items()])
    field_names = ["title", "date", "publicationTitle", "DOI", "publisher", "ISBN"]
    field_ids = {name: i + 1 for i, name in enumerate(field_names)}
    cur.executemany("INSERT INTO fields(fieldID, fieldName) VALUES (?, ?)", [(i, n) for n, i in field_ids.items()])
    cur.execute("INSERT INTO creatorTypes(creatorTypeID, creatorType) VALUES (1, 'author')")

    value_id = 1
    item_id = 1
    creator_id = 1
    created_items: dict[str, int] = {}

    def add_item(item_key: str, type_name: str, data: dict[str, Any]) -> int:
        nonlocal value_id, item_id
        cur.execute(
            "INSERT INTO items(itemID, itemTypeID, key, dateAdded, dateModified, version, synced) VALUES (?, ?, ?, ?, ?, ?, 1)",
            (item_id, type_ids[type_name], item_key, data.get("dateAdded"), data.get("dateModified"), data.get("version", 1)),
        )
        my_id = item_id
        item_id += 1
        for fname in field_names:
            if fname in data and data[fname] is not None:
                cur.execute("INSERT INTO itemDataValues(valueID, value) VALUES (?, ?)", (value_id, str(data[fname])))
                cur.execute("INSERT INTO itemData(itemID, fieldID, valueID) VALUES (?, ?, ?)", (my_id, field_ids[fname], value_id))
                value_id += 1
        return my_id

    for item in fixture["items"]:
        data = item["data"]
        my_id = add_item(item["key"], data["itemType"], data)
        created_items[item["key"]] = my_id
        for order, creator in enumerate(data.get("creators") or []):
            cur.execute(
                "INSERT INTO creators(creatorID, firstName, lastName, fieldMode) VALUES (?, ?, ?, 0)",
                (creator_id, creator.get("firstName"), creator.get("lastName")),
            )
            cur.execute(
                "INSERT INTO itemCreators(itemID, creatorID, creatorTypeID, orderIndex) VALUES (?, ?, 1, ?)",
                (my_id, creator_id, order),
            )
            creator_id += 1

    coll_id = 1
    for coll in fixture["collections"]:
        cur.execute(
            "INSERT INTO collections(collectionID, collectionName, key, parentCollectionID, version, synced) VALUES (?, ?, ?, NULL, ?, 1)",
            (coll_id, coll["data"]["name"], coll["key"], coll["data"].get("version", 1)),
        )
        for item in fixture["items"]:
            cur.execute(
                "INSERT INTO collectionItems(collectionID, itemID, orderIndex) VALUES (?, ?, ?)",
                (coll_id, created_items[item["key"]], 0),
            )
        coll_id += 1

    for parent_key, children in fixture["children"].items():
        parent_id = created_items[parent_key]
        for child in children:
            cdata = child["data"]
            child_id = add_item(child["key"], "attachment", cdata)
            link_mode_int = {"imported_file": 0, "imported_url": 1, "linked_file": 2, "linked_url": 3}.get(
                cdata.get("linkMode", "imported_file"), 0
            )
            cur.execute(
                "INSERT INTO itemAttachments(itemID, parentItemID, linkMode, contentType, path, syncState) VALUES (?, ?, ?, ?, ?, 1)",
                (child_id, parent_id, link_mode_int, cdata.get("contentType"), "storage:" + cdata.get("filename", "file")),
            )
    con.commit()
    con.close()


def query_synthetic_sqlite_ro(db_path: Path) -> dict[str, Any]:
    uri = "file:" + db_path.as_posix() + "?mode=ro"
    con = sqlite3.connect(uri, uri=True)
    con.row_factory = sqlite3.Row
    cur = con.cursor()
    cur.execute("PRAGMA query_only=ON")
    out: dict[str, Any] = {"kind": "SYNTHETIC_SQLITE_READONLY", "db_path_kind": "temp synthetic zotero.sqlite (非真实用户库)"}
    try:
        items = cur.execute(
            """
            SELECT i.itemID, i.key, it.typeName,
                   MAX(CASE WHEN f.fieldName='title' THEN v.value END) AS title,
                   MAX(CASE WHEN f.fieldName='date' THEN v.value END) AS date,
                   MAX(CASE WHEN f.fieldName='DOI' THEN v.value END) AS doi,
                   MAX(CASE WHEN f.fieldName='publicationTitle' THEN v.value END) AS publicationTitle,
                   MAX(CASE WHEN f.fieldName='publisher' THEN v.value END) AS publisher
            FROM items i
            JOIN itemTypes it ON it.itemTypeID = i.itemTypeID
            LEFT JOIN itemData id ON id.itemID = i.itemID
            LEFT JOIN fields f ON f.fieldID = id.fieldID
            LEFT JOIN itemDataValues v ON v.valueID = id.valueID
            WHERE it.typeName NOT IN ('attachment', 'note')
              AND i.itemID NOT IN (SELECT itemID FROM deletedItems)
            GROUP BY i.itemID
            ORDER BY i.itemID
            """
        ).fetchall()
        out["items"] = [dict(r) for r in items]
        authors = cur.execute(
            """
            SELECT i.key, ct.creatorType, c.lastName, c.firstName, ic.orderIndex
            FROM itemCreators ic
            JOIN items i ON i.itemID = ic.itemID
            JOIN creators c ON c.creatorID = ic.creatorID
            JOIN creatorTypes ct ON ct.creatorTypeID = ic.creatorTypeID
            ORDER BY i.itemID, ic.orderIndex
            """
        ).fetchall()
        out["authors"] = [dict(r) for r in authors]
        out["collections"] = [
            dict(r)
            for r in cur.execute(
                """
                SELECT c.key, c.collectionName, i.key AS itemKey
                FROM collectionItems ci
                JOIN collections c ON c.collectionID = ci.collectionID
                JOIN items i ON i.itemID = ci.itemID
                ORDER BY c.collectionID, i.itemID
                """
            ).fetchall()
        ]
        out["attachments"] = [
            dict(r)
            for r in cur.execute(
                """
                SELECT p.key AS parentKey, a.key AS attachmentKey, ia.linkMode, ia.contentType, ia.path
                FROM itemAttachments ia
                JOIN items a ON a.itemID = ia.itemID
                JOIN items p ON p.itemID = ia.parentItemID
                ORDER BY a.itemID
                """
            ).fetchall()
        ]
        # 验证连接确实只读：写操作应失败
        write_blocked = False
        write_error = ""
        try:
            cur.execute("CREATE TABLE should_not_exist (x INTEGER)")
        except sqlite3.OperationalError as exc:
            write_blocked = True
            write_error = str(exc)
        out["write_attempt_blocked_by_readonly"] = write_blocked
        out["write_error"] = write_error
    finally:
        con.close()
    return out


# ---------------- 离线模拟 B：pyzotero + MockTransport ----------------

def pyzotero_offline_mock(fixture: dict[str, Any]) -> dict[str, Any]:
    requests_seen: list[dict[str, Any]] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        path = request.url.path.rstrip("/")
        requests_seen.append(
            {
                "method": request.method,
                "url": str(request.url.copy_with(query=None)),
                "query_keys": sorted(set(request.url.params.keys())),
                "has_authorization_header": "authorization" in {k.lower() for k in request.headers.keys()},
            }
        )
        payload: Any | None = None
        if path == "/users/poc-user-0001/items":
            payload = fixture["items"]
        elif path == "/users/poc-user-0001/collections":
            payload = fixture["collections"]
        elif re.fullmatch(r"/users/poc-user-0001/items/[A-Z0-9]+/children", path):
            key = path.split("/")[-2]
            payload = fixture["children"].get(key, [])
        if payload is None:
            return httpx2.Response(404, headers={"Content-Type": "application/json"}, json={"error": "not found"})
        return httpx2.Response(
            200,
            headers={"Content-Type": "application/json", "Total-Results": str(len(payload))},
            json=payload,
        )

    mock_client = httpx2.Client(transport=httpx2.MockTransport(handler), trust_env=False)
    zot = Zotero(library_id="poc-user-0001", library_type="user", api_key=None, client=mock_client)
    out: dict[str, Any] = {
        "kind": "OFFLINE_MOCK_PYZOTERO",
        "transport": "httpx2.MockTransport（完全离线，无真实网络请求）",
        "pyzotero_version": importlib.metadata.version("pyzotero"),
        "httpx2_version": httpx2.__version__,
        "library_id": "poc-user-0001 (synthetic)",
        "api_key_provided": False,
    }
    items = zot.items(limit=10)
    collections = zot.collections()
    children = zot.children("ABCD1234")
    out["requests_seen"] = requests_seen
    out["items_count"] = len(items)
    out["items_normalized"] = [
        {
            "key": it.get("key") or it.get("data", {}).get("key"),
            "itemType": it.get("data", {}).get("itemType"),
            "title": it.get("data", {}).get("title"),
            "creators": [
                f"{c.get('lastName', '')}, {c.get('firstName', '')}".strip(", ")
                for c in it.get("data", {}).get("creators", [])
            ],
            "DOI": it.get("data", {}).get("DOI"),
        }
        for it in items
    ]
    out["collections_normalized"] = [
        {"key": c.get("key"), "name": c.get("data", {}).get("name"), "numItems": c.get("meta", {}).get("numItems")}
        for c in collections
    ]
    out["children_normalized"] = [
        {
            "key": ch.get("key"),
            "itemType": ch.get("data", {}).get("itemType"),
            "title": ch.get("data", {}).get("title"),
            "contentType": ch.get("data", {}).get("contentType"),
            "linkMode": ch.get("data", {}).get("linkMode"),
            "filename": ch.get("data", {}).get("filename"),
            "parentItem": ch.get("data", {}).get("parentItem"),
        }
        for ch in children
    ]
    out["all_methods_get"] = all(r["method"] == "GET" for r in requests_seen)
    out["authorization_header_sent"] = any(r["has_authorization_header"] for r in requests_seen)
    mock_client.close()
    return out


def inspect_bundled_mcp_server() -> dict[str, Any]:
    """静态查看 pyzotero 1.18 自带的 MCP server（不启动、不调用）。"""
    pkg_dir = Path(pyzotero.__file__).resolve().parent
    mcp_file = pkg_dir / "mcp_server.py"
    out: dict[str, Any] = {
        "file": str(mcp_file),
        "exists": mcp_file.exists(),
        "started_by_poc": False,
    }
    if mcp_file.exists():
        text = mcp_file.read_text(encoding="utf-8")
        tools: list[str] = []
        for m in re.finditer(r"@mcp\.tool\(\)", text):
            tail = text[m.end() : m.end() + 500]
            d = re.search(r"def\s+(\w+)\s*\(", tail)
            if d:
                tools.append(d.group(1))
        out["tool_names_static"] = tools
        out["tool_count"] = len(tools)
        out["has_write_calls_static_hint"] = bool(re.search(r"\.(add_item|update_item|create_items|delete_item)\s*\(", text))
        out["local_key_env"] = "PYZOTERO_LOCAL_API_KEY" if "PYZOTERO_LOCAL_API_KEY" in (
            pkg_dir / "_helpers.py"
        ).read_text(encoding="utf-8") else None
    return out


def main() -> int:
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    result: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "disclaimer": "本机无真实 Zotero 库/无 API Key：真实连接=0；SQLite 与 pyzotero 流程均为离线模拟，不冒充真实用户库。",
        "environment": detect_environment(),
        "real_probes": {
            "local_api": probe_local_api(),
            "external_unauth": probe_external_unauth(),
        },
        "offline_mock_pyzotero": None,
        "synthetic_sqlite": None,
        "pyzotero_bundled_mcp_static": inspect_bundled_mcp_server(),
        "call_log": CALL_LOG,
    }
    tmpdir = Path(tempfile.mkdtemp(prefix="docwise_poc07_zotero_"))
    try:
        sqlite_path = tmpdir / "synthetic_zotero.sqlite"
        build_synthetic_zotero_sqlite(sqlite_path, fixture)
        result["synthetic_sqlite"] = query_synthetic_sqlite_ro(sqlite_path)
        result["synthetic_sqlite"]["fixture_file"] = str(FIXTURE.relative_to(HERE))
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

    result["offline_mock_pyzotero"] = pyzotero_offline_mock(fixture)
    result["call_log"] = dict(CALL_LOG)
    (RESULTS_DIR / "zotero_poc_result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )

    print("== Zotero PoC summary ==")
    print("local_db_found:", result["environment"]["any_local_db_found"])
    print("zotero_install:", result["environment"]["zotero_desktop_install"])
    print("env presence:", result["environment"]["env_keys_presence_only"])
    print("local api:", result["real_probes"]["local_api"])
    print("external unauth:", result["real_probes"]["external_unauth"])
    m = result["offline_mock_pyzotero"]
    print(
        "offline mock: items=%d collections=%d children=%d requests=%d all_get=%s auth_header=%s"
        % (
            m["items_count"],
            len(m["collections_normalized"]),
            len(m["children_normalized"]),
            len(m["requests_seen"]),
            m["all_methods_get"],
            m["authorization_header_sent"],
        )
    )
    s = result["synthetic_sqlite"]
    print(
        "synthetic sqlite: items=%d authors=%d collections=%d attachments=%d write_blocked=%s"
        % (
            len(s["items"]),
            len(s["authors"]),
            len(s["collections"]),
            len(s["attachments"]),
            s["write_attempt_blocked_by_readonly"],
        )
    )
    b = result["pyzotero_bundled_mcp_static"]
    print("pyzotero bundled mcp:", b.get("tool_count"), b.get("tool_names_static"))
    print("call_log:", result["call_log"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
