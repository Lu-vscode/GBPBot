import sqlite3
for p in ["data/nonebot_plugin_orm/db.sqlite3", "data/prod/nonebot_plugin_orm/db.sqlite3"]:
    con = sqlite3.connect("file:" + p + "?mode=ro", uri=True)
    tables = [r[0] for r in con.execute("select name from sqlite_master where type='table'")]
    print(p, tables)
    for t in tables:
        cols = [r[1] for r in con.execute(f"pragma table_info({t})")]
        if "state_id" in cols or "state_key" in cols:
            col = "state_id" if "state_id" in cols else "state_key"
            print(" ", t, con.execute(f"select {col}, count(*) from {t} where {col} like '659%' group by {col}").fetchall())
