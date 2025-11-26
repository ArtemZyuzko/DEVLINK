
from flask import Flask, render_template, request, redirect, url_for, session, g, flash
import sqlite3
from pathlib import Path
from datetime import datetime
from functools import wraps
from werkzeug.security import generate_password_hash, check_password_hash

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "devlink.db"

app = Flask(__name__)
app.config["SECRET_KEY"] = "change-this-secret-key"

# ---------- DB UTILS ----------

def get_db():
    db = getattr(g, "_database", None)
    if db is None:
        db = g._database = sqlite3.connect(DB_PATH)
        db.row_factory = sqlite3.Row
    return db

@app.teardown_appcontext
def close_connection(exception):
    db = getattr(g, "_database", None)
    if db is not None:
        db.close()

def safe_alter(db, sql):
    try:
        db.execute(sql)
        db.commit()
    except Exception:
        db.rollback()

def init_db():
    db = get_db()
    c = db.cursor()
    # базовые таблицы
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            bio TEXT DEFAULT '',
            avatar_url TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );
        """
    )
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            tech_stack TEXT DEFAULT '',
            github_url TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id)
        );
        """
    )
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS posts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            content TEXT NOT NULL,
            image_url TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY(project_id) REFERENCES projects(id),
            FOREIGN KEY(user_id) REFERENCES users(id)
        );
        """
    )
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS likes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            post_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(post_id, user_id),
            FOREIGN KEY(post_id) REFERENCES posts(id),
            FOREIGN KEY(user_id) REFERENCES users(id)
        );
        """
    )
    # новые таблицы
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS project_collaborators (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            role TEXT DEFAULT 'member',
            created_at TEXT NOT NULL,
            UNIQUE(project_id, user_id),
            FOREIGN KEY(project_id) REFERENCES projects(id),
            FOREIGN KEY(user_id) REFERENCES users(id)
        );
        """
    )
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS project_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            content TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(project_id) REFERENCES projects(id),
            FOREIGN KEY(user_id) REFERENCES users(id)
        );
        """
    )
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS project_commits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project_id INTEGER NOT NULL,
            hash TEXT NOT NULL,
            message TEXT NOT NULL,
            branch TEXT DEFAULT 'main',
            author TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY(project_id) REFERENCES projects(id)
        );
        """
    )
    # на случай старой БД — мягкие ALTER'ы
    safe_alter(db, "ALTER TABLE projects ADD COLUMN github_url TEXT DEFAULT ''")
    db.commit()

@app.before_request
def before_request():
    init_db()
    g.user = None
    user_id = session.get("user_id")
    if user_id is not None:
        db = get_db()
        user = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        g.user = user

def login_required(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not g.user:
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return wrapper

# ---------- AUTH ----------

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not username or not email or not password:
            flash("Заполни все поля", "error")
            return render_template("register.html")

        db = get_db()
        try:
            db.execute(
                "INSERT INTO users (username, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                (username, email, generate_password_hash(password), datetime.utcnow().isoformat())
            )
            db.commit()
        except sqlite3.IntegrityError:
            flash("Такой логин или email уже заняты", "error")
            return render_template("register.html")

        flash("Аккаунт создан, можешь войти", "success")
        return redirect(url_for("login"))

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email_or_username = request.form.get("email_or_username", "").strip()
        password = request.form.get("password", "")

        db = get_db()
        user = db.execute(
            "SELECT * FROM users WHERE email = ? OR username = ?",
            (email_or_username.lower(), email_or_username)
        ).fetchone()

        if user and check_password_hash(user["password_hash"], password):
            session["user_id"] = user["id"]
            flash("Рад видеть, ты в сети ✨", "success")
            return redirect(url_for("feed"))
        else:
            flash("Неверный логин/пароль", "error")

    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("Ты вышел из аккаунта", "info")
    return redirect(url_for("index"))

# ---------- CORE PAGES ----------

@app.route("/")
def index():
    if g.user:
        return redirect(url_for("feed"))
    db = get_db()
    stats = db.execute(
        """
        SELECT 
            (SELECT COUNT(*) FROM users) as users_count,
            (SELECT COUNT(*) FROM projects) as projects_count,
            (SELECT COUNT(*) FROM posts) as posts_count
        """
    ).fetchone()
    return render_template("landing.html", stats=stats)


@app.route("/feed")
@login_required
def feed():
    db = get_db()
    posts = db.execute(
        """
        SELECT p.id, p.content, p.image_url, p.created_at,
               u.username, u.avatar_url,
               pr.title AS project_title
        FROM posts p
        JOIN users u ON u.id = p.user_id
        JOIN projects pr ON pr.id = p.project_id
        ORDER BY p.created_at DESC
        LIMIT 50;
        """
    ).fetchall()
    return render_template("feed.html", posts=posts)


@app.route("/u/<username>")
def profile(username):
    db = get_db()
    user = db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    if not user:
        return "Пользователь не найден", 404

    projects = db.execute(
        "SELECT * FROM projects WHERE user_id = ? ORDER BY created_at DESC",
        (user["id"],)
    ).fetchall()

    # статистика
    stats = db.execute(
        """
        SELECT 
          (SELECT COUNT(*) FROM projects WHERE user_id = ?) as projects_count,
          (SELECT COUNT(*) FROM posts WHERE user_id = ?) as posts_count
        """,
        (user["id"], user["id"])
    ).fetchone()

    return render_template("profile.html", profile_user=user, projects=projects, stats=stats)

# ---------- PROJECTS & COLLABS ----------

@app.route("/projects/new", methods=["GET", "POST"])
@login_required
def new_project():
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        tech_stack = request.form.get("tech_stack", "").strip()
        github_url = request.form.get("github_url", "").strip()

        if not title:
            flash("Название проекта обязательно", "error")
            return render_template("new_project.html")

        db = get_db()
        db.execute(
            """
            INSERT INTO projects (user_id, title, description, tech_stack, github_url, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (g.user["id"], title, description, tech_stack, github_url, datetime.utcnow().isoformat())
        )
        db.commit()
        flash("Проект создан", "success")
        return redirect(url_for("profile", username=g.user["username"]))

    return render_template("new_project.html")


def is_project_owner(project, user):
    return user and project["user_id"] == user["id"]


@app.route("/projects/<int:project_id>", methods=["GET"])
def project_view(project_id):
    db = get_db()
    project = db.execute(
        """
        SELECT p.*, u.username, u.avatar_url
        FROM projects p
        JOIN users u ON u.id = p.user_id
        WHERE p.id = ?
        """,
        (project_id,)
    ).fetchone()

    if not project:
        return "Проект не найден", 404

    collaborators = db.execute(
        """
        SELECT pc.*, u.username 
        FROM project_collaborators pc
        JOIN users u ON u.id = pc.user_id
        WHERE pc.project_id = ?
        ORDER BY pc.created_at ASC
        """,
        (project_id,)
    ).fetchall()

    posts = db.execute(
        """
        SELECT p.*, u.username, u.avatar_url
        FROM posts p
        JOIN users u ON u.id = p.user_id
        WHERE p.project_id = ?
        ORDER BY p.created_at DESC
        """,
        (project_id,)
    ).fetchall()

    commits = db.execute(
        """
        SELECT * FROM project_commits
        WHERE project_id = ?
        ORDER BY created_at DESC
        """,
        (project_id,)
    ).fetchall()

    messages = db.execute(
        """
        SELECT m.*, u.username 
        FROM project_messages m
        JOIN users u ON u.id = m.user_id
        WHERE m.project_id = ?
        ORDER BY m.created_at DESC
        LIMIT 50
        """,
        (project_id,)
    ).fetchall()

    owner_flag = is_project_owner(project, g.user)

    return render_template(
        "project.html",
        project=project,
        posts=posts,
        collaborators=collaborators,
        commits=commits,
        messages=messages,
        owner_flag=owner_flag
    )


@app.route("/projects/<int:project_id>/invite", methods=["POST"])
@login_required
def invite_collaborator(project_id):
    db = get_db()
    project = db.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not project:
        return "Проект не найден", 404

    if not is_project_owner(project, g.user):
        flash("Только владелец проекта может приглашать людей", "error")
        return redirect(url_for("project_view", project_id=project_id))

    username = request.form.get("username", "").strip()
    role = request.form.get("role", "member").strip() or "member"

    target_user = db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    if not target_user:
        flash("Такого пользователя нет", "error")
        return redirect(url_for("project_view", project_id=project_id))

    try:
        db.execute(
            """
            INSERT INTO project_collaborators (project_id, user_id, role, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (project_id, target_user["id"], role, datetime.utcnow().isoformat())
        )
        db.commit()
        flash(f"{username} добавлен в проект как {role}", "success")
    except sqlite3.IntegrityError:
        flash("Этот пользователь уже в проекте", "info")

    return redirect(url_for("project_view", project_id=project_id))


@app.route("/projects/<int:project_id>/update", methods=["POST"])
@login_required
def project_update(project_id):
    db = get_db()
    project = db.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not project:
        return "Проект не найден", 404

    # апдейт по прогрессу
    content = request.form.get("content", "").strip()
    image_url = request.form.get("image_url", "").strip()
    if content:
        db.execute(
            """
            INSERT INTO posts (project_id, user_id, content, image_url, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (project_id, g.user["id"], content, image_url, datetime.utcnow().isoformat())
        )
        db.commit()
        flash("Апдейт по проекту добавлен", "success")

    return redirect(url_for("project_view", project_id=project_id))


@app.route("/projects/<int:project_id>/commit", methods=["POST"])
@login_required
def add_commit(project_id):
    db = get_db()
    project = db.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not project:
        return "Проект не найден", 404

    if not (is_project_owner(project, g.user)):
        flash("Коммиты в этом интерфейсе может добавлять только владелец проекта", "error")
        return redirect(url_for("project_view", project_id=project_id))

    message = request.form.get("message", "").strip()
    branch = request.form.get("branch", "main").strip() or "main"
    short_hash = request.form.get("hash", "").strip()

    if not message:
        flash("Сообщение коммита обязательно", "error")
        return redirect(url_for("project_view", project_id=project_id))

    if not short_hash:
        # примитивный генератор псевдо-хэша
        short_hash = hex(abs(hash(message + datetime.utcnow().isoformat())))[2:9]

    db.execute(
        """
        INSERT INTO project_commits (project_id, hash, message, branch, author, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (project_id, short_hash, message, branch, g.user["username"], datetime.utcnow().isoformat())
    )
    db.commit()
    flash("Коммит добавлен в Git-ленту проекта", "success")
    return redirect(url_for("project_view", project_id=project_id))


@app.route("/projects/<int:project_id>/chat", methods=["POST"])
@login_required
def project_chat(project_id):
    db = get_db()
    project = db.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
    if not project:
        return "Проект не найден", 404

    content = request.form.get("content", "").strip()
    if content:
        db.execute(
            """
            INSERT INTO project_messages (project_id, user_id, content, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (project_id, g.user["id"], content, datetime.utcnow().isoformat())
        )
        db.commit()

    return redirect(url_for("project_view", project_id=project_id))

# ---------- LIKES ----------

@app.route("/posts/<int:post_id>/like", methods=["POST"])
@login_required
def like_post(post_id):
    db = get_db()
    existing = db.execute(
        "SELECT * FROM likes WHERE post_id = ? AND user_id = ?",
        (post_id, g.user["id"])
    ).fetchone()

    if existing:
        db.execute("DELETE FROM likes WHERE id = ?", (existing["id"],))
    else:
        db.execute(
            "INSERT INTO likes (post_id, user_id, created_at) VALUES (?, ?, ?)",
            (post_id, g.user["id"], datetime.utcnow().isoformat())
        )
    db.commit()
    return redirect(request.referrer or url_for("feed"))


@app.context_processor
def inject_now():
    return {"now": datetime.utcnow()}

if __name__ == "__main__":
    app.run(debug=True)
