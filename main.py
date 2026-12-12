"""
King of Loop - บอทเช็คแต้ม
ส่งผลงานต้องแนบ "รูป" + "รายชื่อ" เสมอ

แต้มต่อ 1 รายการ (ให้ทุกคนที่อยู่ในรายชื่อ):
  AIRDROP = 3 แต้ม | งัดร้าน = 2 แต้ม | loop = 1 แต้ม

คำสั่ง:
  /kol add         ส่งผลงาน (เลือกประเภท + แนบรูป + ใส่รายชื่อ)
  /kol check       เช็คแต้มรายบุคคล
  /kol top         อันดับ King of Loop (Top 10)
  /kol remove      ลบรายการที่ส่งผิด (ต้องมีสิทธิ์ Manage Messages)
"""
import os
import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import discord
from discord import app_commands
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN")
GUILD_ID = os.getenv("GUILD_ID")  # ใส่ไว้เพื่อให้คำสั่ง /kol ขึ้นทันที (ไม่ใส่ก็ได้ แต่ Discord อาจใช้เวลานานกว่าจะเห็นคำสั่ง)

DB_PATH = "kol.db"
IMAGE_DIR = Path("proofs")
IMAGE_DIR.mkdir(exist_ok=True)

# ---- ตั้งค่าแต้มตรงนี้ ----
CATEGORIES = {
    "airdrop": {"label": "AIRDROP", "points": 3},
    "ngaeng": {"label": "งัดร้าน", "points": 2},
    "loop": {"label": "loop", "points": 1},
}
MAX_NAMES = 20
MAX_NAME_LEN = 40
# --------------------------


# ===================== Database =====================
def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with closing(db()) as conn, conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS entries (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id     INTEGER NOT NULL,
                category     TEXT    NOT NULL,
                points       INTEGER NOT NULL,
                image_path   TEXT    NOT NULL,
                submitted_by INTEGER NOT NULL,
                created_at   INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS entry_names (
                entry_id INTEGER NOT NULL,
                name     TEXT    NOT NULL,
                name_key TEXT    NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_entry_names_key ON entry_names (name_key);
            CREATE INDEX IF NOT EXISTS idx_entry_names_entry ON entry_names (entry_id);
            """
        )


def add_entry(guild_id, category, points, image_path, user_id, names) -> int:
    with closing(db()) as conn, conn:
        cur = conn.execute(
            "INSERT INTO entries (guild_id, category, points, image_path, submitted_by, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (guild_id, category, points, str(image_path), user_id, int(time.time())),
        )
        entry_id = cur.lastrowid
        conn.executemany(
            "INSERT INTO entry_names (entry_id, name, name_key) VALUES (?, ?, ?)",
            [(entry_id, n, n.casefold()) for n in names],
        )
    return entry_id


def get_totals(guild_id):
    with closing(db()) as conn:
        return conn.execute(
            """
            SELECT n.name_key AS nkey, MIN(n.name) AS name,
                   SUM(e.points) AS total, COUNT(*) AS entries
            FROM entry_names n JOIN entries e ON e.id = n.entry_id
            WHERE e.guild_id = ?
            GROUP BY n.name_key
            ORDER BY total DESC, MIN(e.created_at) ASC
            """,
            (guild_id,),
        ).fetchall()


def get_person(guild_id, name_key):
    with closing(db()) as conn:
        by_cat = conn.execute(
            """
            SELECT e.category AS category, COUNT(*) AS c, SUM(e.points) AS p
            FROM entry_names n JOIN entries e ON e.id = n.entry_id
            WHERE e.guild_id = ? AND n.name_key = ?
            GROUP BY e.category
            """,
            (guild_id, name_key),
        ).fetchall()
        recent = conn.execute(
            """
            SELECT e.id AS id, e.category AS category, e.points AS points,
                   e.image_path AS image_path, e.created_at AS created_at
            FROM entry_names n JOIN entries e ON e.id = n.entry_id
            WHERE e.guild_id = ? AND n.name_key = ?
            ORDER BY e.id DESC LIMIT 5
            """,
            (guild_id, name_key),
        ).fetchall()
    return by_cat, recent


def remove_entry(guild_id, entry_id):
    with closing(db()) as conn, conn:
        row = conn.execute(
            "SELECT image_path FROM entries WHERE id = ? AND guild_id = ?",
            (entry_id, guild_id),
        ).fetchone()
        if row is None:
            return None
        conn.execute("DELETE FROM entry_names WHERE entry_id = ?", (entry_id,))
        conn.execute("DELETE FROM entries WHERE id = ?", (entry_id,))
    return row["image_path"]


# ===================== Helpers =====================
def parse_names(raw: str) -> list[str]:
    """แยกรายชื่อด้วย , ; หรือขึ้นบรรทัดใหม่ (ตัดชื่อซ้ำออก)"""
    seen: dict[str, str] = {}
    for part in re.split(r"[,;\n]+", raw):
        name = part.strip()
        if name:
            seen.setdefault(name.casefold(), name[:MAX_NAME_LEN])
    return list(seen.values())


def label_of(category: str) -> str:
    return CATEGORIES.get(category, {"label": category})["label"]


# ===================== Bot =====================
class KolBot(discord.Client):
    def __init__(self):
        super().__init__(intents=discord.Intents.default())
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self):
        init_db()
        self.tree.add_command(kol)
        if GUILD_ID:
            guild = discord.Object(id=int(GUILD_ID))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()
        print("Slash commands synced", flush=True)

    async def on_ready(self):
        print(f"Logged in as {self.user}", flush=True)


bot = KolBot()
kol = app_commands.Group(name="kol", description="King of Loop - ระบบเช็คแต้ม", guild_only=True)


@kol.command(name="add", description="ส่งผลงาน: แนบรูป + รายชื่อ เพื่อเก็บแต้ม")
@app_commands.describe(
    category="ประเภท (AIRDROP 3 / งัดร้าน 2 / loop 1)",
    image="รูปหลักฐาน",
    names="รายชื่อ คั่นด้วยคอมมา เช่น เอ, บี, ซี",
)
@app_commands.choices(
    category=[
        app_commands.Choice(name=f"{v['label']} ({v['points']} แต้ม)", value=k)
        for k, v in CATEGORIES.items()
    ]
)
async def kol_add(
    interaction: discord.Interaction,
    category: app_commands.Choice[str],
    image: discord.Attachment,
    names: str,
):
    # ตรวจก่อน defer เพื่อให้ข้อความ error เห็นเฉพาะคนส่ง
    if not (image.content_type or "").startswith("image/"):
        await interaction.response.send_message("❌ ไฟล์ที่แนบต้องเป็นรูปภาพเท่านั้น", ephemeral=True)
        return

    name_list = parse_names(names)
    if not name_list:
        await interaction.response.send_message("❌ ต้องใส่รายชื่ออย่างน้อย 1 คน", ephemeral=True)
        return
    if len(name_list) > MAX_NAMES:
        await interaction.response.send_message(f"❌ ใส่รายชื่อได้สูงสุด {MAX_NAMES} คนต่อรายการ", ephemeral=True)
        return

    await interaction.response.defer()

    cat = CATEGORIES[category.value]
    ext = (Path(image.filename).suffix or ".png").lower()
    path = IMAGE_DIR / f"{interaction.guild_id}_{int(time.time() * 1000)}{ext}"
    try:
        await image.save(path)  # เก็บรูปไว้เอง เพราะลิงก์รูปของ Discord หมดอายุได้
    except discord.HTTPException:
        await interaction.followup.send("❌ ดาวน์โหลดรูปไม่สำเร็จ ลองส่งใหม่อีกครั้ง", ephemeral=True)
        return

    entry_id = add_entry(
        interaction.guild_id, category.value, cat["points"], path, interaction.user.id, name_list
    )

    embed = discord.Embed(
        title="✅ บันทึกแต้มแล้ว",
        description="**รายชื่อ**\n" + "\n".join(f"• {n}" for n in name_list),
        color=discord.Color.gold(),
    )
    embed.add_field(name="ประเภท", value=cat["label"])
    embed.add_field(name="แต้มต่อคน", value=str(cat["points"]))
    embed.add_field(name="รหัสรายการ", value=f"#{entry_id}")
    embed.set_footer(text=f"ส่งโดย {interaction.user.display_name}")
    embed.set_image(url=f"attachment://proof{ext}")

    await interaction.followup.send(embed=embed, file=discord.File(path, filename=f"proof{ext}"))


@kol.command(name="check", description="เช็คแต้มของแต่ละคน")
@app_commands.describe(name="ชื่อที่ต้องการเช็ค")
async def kol_check(interaction: discord.Interaction, name: str):
    key = name.strip().casefold()
    by_cat, recent = get_person(interaction.guild_id, key)
    if not by_cat:
        await interaction.response.send_message(f"ไม่พบแต้มของ **{name.strip()}**", ephemeral=True)
        return

    totals = get_totals(interaction.guild_id)
    rank = next((i for i, r in enumerate(totals, 1) if r["nkey"] == key), None)
    display = next((r["name"] for r in totals if r["nkey"] == key), name.strip())
    total = sum(r["p"] for r in by_cat)

    embed = discord.Embed(title=f"🏆 แต้มของ {display}", color=discord.Color.gold())
    embed.description = f"**รวม {total} แต้ม**" + (f"  •  อันดับ {rank}/{len(totals)}" if rank else "")
    for r in by_cat:
        embed.add_field(name=label_of(r["category"]), value=f"{r['c']} ครั้ง = {r['p']} แต้ม")
    embed.add_field(
        name="รายการล่าสุด",
        value="\n".join(
            f"#{r['id']} • {label_of(r['category'])} (+{r['points']}) • <t:{r['created_at']}:d>"
            for r in recent
        ),
        inline=False,
    )

    kwargs = {"embed": embed}
    latest = Path(recent[0]["image_path"])
    if latest.exists():
        embed.set_image(url=f"attachment://proof{latest.suffix}")
        kwargs["file"] = discord.File(latest, filename=f"proof{latest.suffix}")
    await interaction.response.send_message(**kwargs)


@kol.command(name="top", description="อันดับ King of Loop (Top 10)")
async def kol_top(interaction: discord.Interaction):
    rows = get_totals(interaction.guild_id)[:10]
    if not rows:
        await interaction.response.send_message("ยังไม่มีใครมีแต้มเลย 😴", ephemeral=True)
        return

    medals = {1: "🥇", 2: "🥈", 3: "🥉"}
    lines = [
        f"{medals.get(i, f'`{i}.`')} **{r['name']}** — {r['total']} แต้ม ({r['entries']} ครั้ง)"
        for i, r in enumerate(rows, 1)
    ]
    embed = discord.Embed(
        title="👑 King of Loop",
        description=f"ตอนนี้ราชาคือ **{rows[0]['name']}**\n\n" + "\n".join(lines),
        color=discord.Color.gold(),
    )
    embed.set_footer(text=" | ".join(f"{v['label']} {v['points']}" for v in CATEGORIES.values()))
    await interaction.response.send_message(embed=embed)


@kol.command(name="remove", description="ลบรายการที่ส่งผิด (เฉพาะแอดมิน/ผู้ดูแล)")
@app_commands.describe(entry_id="รหัสรายการ เช่น 12")
async def kol_remove(interaction: discord.Interaction, entry_id: int):
    if not interaction.user.guild_permissions.manage_messages:
        await interaction.response.send_message("❌ คำสั่งนี้สำหรับผู้ดูแลเท่านั้น", ephemeral=True)
        return
    image_path = remove_entry(interaction.guild_id, entry_id)
    if image_path is None:
        await interaction.response.send_message(f"ไม่พบรายการ #{entry_id}", ephemeral=True)
        return
    Path(image_path).unlink(missing_ok=True)
    await interaction.response.send_message(f"🗑️ ลบรายการ #{entry_id} แล้ว")


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("ไม่พบ DISCORD_TOKEN — สร้างไฟล์ .env ตาม .env.example ก่อน")
    bot.run(TOKEN)
