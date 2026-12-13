from contextlib import closing, contextmanager
from dataclasses import dataclass
import os
from pathlib import Path
import sqlite3

import numpy as np

DATABASE = Path(os.environ["LOCALAPPDATA"]) / "PhotoSorter" / "buffalo_l.sqlite3"


@dataclass
class Profile:
    id: int
    name: str
    enabled: bool
    samples: list


@contextmanager
def database():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(DATABASE)) as db, db:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA secure_delete=ON")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS person(
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
                folded TEXT UNIQUE NOT NULL, enabled INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS sample(
                person INTEGER REFERENCES person(id) ON DELETE CASCADE,
                vector BLOB NOT NULL, thumbnail BLOB NOT NULL,
                UNIQUE(person, vector));
        """)
        yield db


def profiles():
    if not DATABASE.exists():
        return []
    with database() as db:
        people = {pid: Profile(pid, name, bool(enabled), []) for pid, name, enabled in
                  db.execute("SELECT id,name,enabled FROM person ORDER BY id")}
        for pid, vector, thumbnail in db.execute("SELECT person,vector,thumbnail FROM sample ORDER BY rowid"):
            people[pid].samples.append((np.frombuffer(vector, dtype=np.float32), thumbnail))
        return list(people.values())


def save_profile(profile):
    with database() as db:
        values = profile.name, profile.name.casefold(), profile.enabled
        if profile.id:
            pid = profile.id
            if not db.execute("UPDATE person SET name=?,folded=?,enabled=? WHERE id=?", (*values, pid)).rowcount:
                raise ValueError("Профиль уже удалён.")
            db.execute("DELETE FROM sample WHERE person=?", (pid,))
        else:
            pid = db.execute("INSERT INTO person(name,folded,enabled) VALUES(?,?,?)", values).lastrowid
        db.executemany("INSERT INTO sample VALUES(?,?,?)",
                       [(pid, vector.tobytes(), image) for vector, image in profile.samples])


def delete_profile(pid):
    with database() as db:
        db.execute("DELETE FROM person WHERE id=?", (pid,))
