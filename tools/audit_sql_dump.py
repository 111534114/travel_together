"""Audit phpMyAdmin INSERT data against declared single-column foreign keys."""

import re
import sys
from collections import Counter
from pathlib import Path


def split_sql(text, separator):
    parts = []
    start = 0
    quoted = False
    escaped = False
    for pos, char in enumerate(text):
        if escaped:
            escaped = False
        elif char == "\\" and quoted:
            escaped = True
        elif char == "'":
            quoted = not quoted
        elif char == separator and not quoted:
            parts.append(text[start:pos].strip())
            start = pos + 1
    parts.append(text[start:].strip())
    return parts


def rows_from_values(values):
    rows = []
    depth = 0
    quoted = False
    escaped = False
    start = None
    for pos, char in enumerate(values):
        if escaped:
            escaped = False
        elif char == "\\" and quoted:
            escaped = True
        elif char == "'":
            quoted = not quoted
        elif not quoted:
            if char == "(":
                if depth == 0:
                    start = pos + 1
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    rows.append(split_sql(values[start:pos], ","))
    if quoted or depth:
        raise ValueError("Unbalanced SQL VALUES")
    return rows


def main(path):
    dump = Path(path).read_text(encoding="utf-8-sig")
    inserts = re.finditer(
        r"INSERT INTO `(?P<table>[^`]+)` \((?P<cols>[^)]+)\) VALUES\s*"
        r"(?P<values>.*?);(?=\s*(?:--|INSERT INTO|ALTER TABLE|CREATE TABLE|COMMIT;|/\*|$))",
        dump,
        re.DOTALL,
    )
    tables = {}
    for match in inserts:
        table = match["table"]
        cols = [col.strip(" `") for col in match["cols"].split(",")]
        records = tables.setdefault(table, [])
        for row in rows_from_values(match["values"]):
            if len(row) != len(cols):
                raise ValueError(f"{table}: {len(row)} values, {len(cols)} columns")
            records.append(dict(zip(cols, row)))

    constraints = re.finditer(
        r"ALTER TABLE `(?P<child>[^`]+)`\s+(?P<body>.*?);",
        dump,
        re.DOTALL,
    )
    failures = []
    count = 0
    for statement in constraints:
        for fk in re.finditer(
            r"FOREIGN KEY \(`(?P<column>[^`]+)`\) REFERENCES `(?P<parent>[^`]+)` \(`(?P<parent_col>[^`]+)`\)",
            statement["body"],
        ):
            count += 1
            child, column = statement["child"], fk["column"]
            parent, parent_col = fk["parent"], fk["parent_col"]
            parent_ids = {row[parent_col] for row in tables.get(parent, [])}
            missing = Counter(
                row[column] for row in tables.get(child, [])
                if row[column].upper() != "NULL" and row[column] not in parent_ids
            )
            if missing:
                failures.append((child, column, parent, parent_col, missing))
    print(f"Tables with INSERTs: {len(tables)}; foreign keys: {count}; broken: {len(failures)}")
    for child, column, parent, parent_col, missing in failures:
        print(f"{child}.{column} -> {parent}.{parent_col}: {dict(missing)}")

    if len(sys.argv) > 2:
        if any(parent != "users" or parent_col != "user_id" for _, _, parent, parent_col, _ in failures):
            raise ValueError("Non-user foreign key gaps require manual review")
        ids = sorted({int(value) for _, _, _, _, missing in failures for value in missing})
        user_insert = re.search(
            r"INSERT INTO `users` \((?P<cols>[^)]+)\) VALUES\s*(?P<values>.*?);(?=\s*--)",
            dump,
            re.DOTALL,
        )
        if user_insert is None:
            raise ValueError("Expected phpMyAdmin users INSERT not found")
        cols = [col.strip(" `") for col in user_insert["cols"].split(",")]
        expected = [
            "user_id", "username", "password_hash", "google_sub", "line_sub",
            "line_friend", "full_name", "nickname", "email", "phone",
            "birthdate", "avatar_path", "role", "status", "last_login_at",
            "created_at", "updated_at",
        ]
        if cols != expected:
            raise ValueError("Unexpected users schema; refusing to write")
        placeholders = [
            f"({uid}, 'deleted_user_{uid}', NULL, NULL, NULL, 0, "
            f"'已刪除會員 {uid}', '已刪除會員', 'deleted_user_{uid}@invalid.example', "
            "NULL, NULL, NULL, 'member', 'deleted', NULL, "
            "'2026-12-02 00:00:00', '2026-12-02 00:00:00')"
            for uid in ids
        ]
        repaired = (
            dump[:user_insert.end() - 1]
            + ",\n" + ",\n".join(placeholders) + ";"
            + dump[user_insert.end():]
        )
        output = Path(sys.argv[2])
        if output.exists():
            raise FileExistsError(output)
        output.write_text(repaired, encoding="utf-8")
        print(f"Wrote {output} with disabled placeholder users: {ids}")


if __name__ == "__main__":
    main(sys.argv[1])
