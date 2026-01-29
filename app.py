from pathlib import Path
import sqlite3

from flask import Flask, jsonify, redirect, render_template, request, url_for

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "notebooks.db"


def get_db_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_default_user():
    """Ensure there is at least one demo user we can attach notebooks to."""
    conn = get_db_connection()
    cur = conn.cursor()
    # Create a demo user with id=1 if it does not exist
    cur.execute(
        "INSERT OR IGNORE INTO Users (id, name, email) VALUES (?, ?, ?)",
        (1, "Demo User", "demo@example.com"),
    )
    conn.commit()
    conn.close()


app = Flask(__name__)


@app.route("/")
def index():
    """Render the main HTML UI listing notes and allowing creation of new ones."""
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT n.id,
               n.title,
               n.content,
               n.created_at,
               IFNULL(GROUP_CONCAT(t.name, ', '), '') AS tags
        FROM Notebooks AS n
        LEFT JOIN NotebookTags AS nt ON n.id = nt.notebook_id
        LEFT JOIN Tags AS t ON nt.tag_id = t.id
        WHERE n.user_id = ?
        GROUP BY n.id
        ORDER BY n.created_at DESC
        """,
        (1,),
    )
    notes = cur.fetchall()
    conn.close()
    return render_template("index.html", notes=notes)


@app.route("/notes", methods=["POST"])
def create_note():
    """Create a new note from the HTML form and redirect back to the index."""
    title = request.form.get("title", "").strip()
    content = request.form.get("content", "").strip()
    tags_raw = request.form.get("tags", "").strip()

    if not title and not content:
        return redirect(url_for("index"))

    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO Notebooks (user_id, title, content) VALUES (?, ?, ?)",
        (1, title, content),
    )
    notebook_id = cur.lastrowid

    if tags_raw:
        tag_names = [t.strip() for t in tags_raw.split(",") if t.strip()]
        for name in tag_names:
            # Ensure tag exists
            cur.execute("INSERT OR IGNORE INTO Tags (name) VALUES (?)", (name,))
            cur.execute("SELECT id FROM Tags WHERE name = ?", (name,))
            tag_row = cur.fetchone()
            if tag_row is not None:
                tag_id = tag_row[0]
                cur.execute(
                    "INSERT OR IGNORE INTO NotebookTags (notebook_id, tag_id) VALUES (?, ?)",
                    (notebook_id, tag_id),
                )

    conn.commit()
    conn.close()
    return redirect(url_for("index"))


@app.route("/notes/<int:note_id>/delete", methods=["POST"])
def delete_note(note_id: int):
    """Delete a note (and its tag associations via ON DELETE CASCADE)."""
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("DELETE FROM Notebooks WHERE id = ? AND user_id = ?", (note_id, 1))
    conn.commit()
    conn.close()
    return redirect(url_for("index"))


# --- JSON API endpoints ---


@app.get("/api/notes")
def api_list_notes():
    """Return all notes for the demo user as JSON."""
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute(
        """
        SELECT n.id,
               n.title,
               n.content,
               n.created_at,
               IFNULL(GROUP_CONCAT(t.name, ', '), '') AS tags
        FROM Notebooks AS n
        LEFT JOIN NotebookTags AS nt ON n.id = nt.notebook_id
        LEFT JOIN Tags AS t ON nt.tag_id = t.id
        WHERE n.user_id = ?
        GROUP BY n.id
        ORDER BY n.created_at DESC
        """,
        (1,),
    )
    rows = cur.fetchall()
    conn.close()

    notes = []
    for row in rows:
        tags_list = [t.strip() for t in row[4].split(",") if t.strip()] if row[4] else []
        notes.append(
            {
                "id": row[0],
                "title": row[1],
                "content": row[2],
                "created_at": row[3],
                "tags": tags_list,
            }
        )

    return jsonify(notes)


@app.post("/api/notes")
def api_create_note():
    data = request.get_json(silent=True) or {}
    title = (data.get("title") or "").strip()
    content = (data.get("content") or "").strip()
    tags = data.get("tags") or []

    if not isinstance(tags, list):
        return jsonify({"error": "'tags' must be a list"}), 400

    if not title and not content:
        return jsonify({"error": "title or content is required"}), 400

    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO Notebooks (user_id, title, content) VALUES (?, ?, ?)",
        (1, title, content),
    )
    notebook_id = cur.lastrowid

    for name in tags:
        name = str(name).strip()
        if not name:
            continue
        cur.execute("INSERT OR IGNORE INTO Tags (name) VALUES (?)", (name,))
        cur.execute("SELECT id FROM Tags WHERE name = ?", (name,))
        tag_row = cur.fetchone()
        if tag_row is not None:
            tag_id = tag_row[0]
            cur.execute(
                "INSERT OR IGNORE INTO NotebookTags (notebook_id, tag_id) VALUES (?, ?)",
                (notebook_id, tag_id),
            )

    conn.commit()
    conn.close()

    return jsonify({"id": notebook_id, "title": title, "content": content, "tags": tags}), 201


@app.put("/api/notes/<int:note_id>")
def api_update_note(note_id: int):
    data = request.get_json(silent=True) or {}
    title = data.get("title")
    content = data.get("content")
    tags = data.get("tags")

    conn = get_db_connection()
    cur = conn.cursor()

    cur.execute("SELECT id FROM Notebooks WHERE id = ? AND user_id = ?", (note_id, 1))
    if cur.fetchone() is None:
        conn.close()
        return jsonify({"error": "note not found"}), 404

    # Update title/content if provided
    if title is not None:
        cur.execute("UPDATE Notebooks SET title = ? WHERE id = ?", (title, note_id))
    if content is not None:
        cur.execute("UPDATE Notebooks SET content = ? WHERE id = ?", (content, note_id))

    # Optionally replace tags
    if tags is not None:
        if not isinstance(tags, list):
            conn.close()
            return jsonify({"error": "'tags' must be a list"}), 400
        # Clear old mappings
        cur.execute("DELETE FROM NotebookTags WHERE notebook_id = ?", (note_id,))
        for name in tags:
            name = str(name).strip()
            if not name:
                continue
            cur.execute("INSERT OR IGNORE INTO Tags (name) VALUES (?)", (name,))
            cur.execute("SELECT id FROM Tags WHERE name = ?", (name,))
            tag_row = cur.fetchone()
            if tag_row is not None:
                tag_id = tag_row[0]
                cur.execute(
                    "INSERT OR IGNORE INTO NotebookTags (notebook_id, tag_id) VALUES (?, ?)",
                    (note_id, tag_id),
                )

    conn.commit()
    conn.close()
    return jsonify({"status": "ok"})


@app.delete("/api/notes/<int:note_id>")
def api_delete_note(note_id: int):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("DELETE FROM Notebooks WHERE id = ? AND user_id = ?", (note_id, 1))
    changes = cur.rowcount
    conn.commit()
    conn.close()

    if changes == 0:
        return jsonify({"error": "note not found"}), 404
    return jsonify({"status": "deleted"})

if __name__ == "__main__":
    init_default_user()
    app.run(debug=True, port=5001)
