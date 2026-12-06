import os
import time
from functools import wraps
from flask import Flask, render_template, redirect, url_for, request, flash, abort
from flask_login import LoginManager, login_user, logout_user, login_required, current_user
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

try:
    import cloudinary
    import cloudinary.uploader
except ImportError:
    cloudinary = None

from models import db, User, LostFoundItem, Claim, ShareItem, BorrowRequest, Review, Notification

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "campusshelf_secret_key_2026")

# Use Neon PostgreSQL on Vercel (DATABASE_URL), fallback to local SQLite on your PC
db_url = os.environ.get("DATABASE_URL", "sqlite:///campusshelf.db")
if db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql://", 1)

app.config["SQLALCHEMY_DATABASE_URI"] = db_url
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["UPLOAD_FOLDER"] = os.path.join(app.root_path, "static", "uploads")
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024  # 5 MB

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}
CATEGORIES = ["Electronics", "Books & Notes", "Lab Gear", "ID & Keys", "Accessories", "Other"]

# Create local upload folders safely (ignored on Vercel read-only filesystem)
try:
    os.makedirs(os.path.join(app.config["UPLOAD_FOLDER"], "shareshelf"), exist_ok=True)
    os.makedirs(os.path.join(app.config["UPLOAD_FOLDER"], "lostfound"), exist_ok=True)
except OSError:
    pass

# Configure Cloudinary if CLOUDINARY_URL is set
if cloudinary and os.environ.get("CLOUDINARY_URL"):
    cloudinary.config(secure=True)

db.init_app(app)

login_manager = LoginManager()
login_manager.login_view = "login"
login_manager.init_app(app)


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def save_upload(file_storage, subfolder):
    if not file_storage or file_storage.filename == "":
        return None
    if not allowed_file(file_storage.filename):
        return None

    # On Vercel (with CLOUDINARY_URL), upload permanently to Cloudinary
    if cloudinary and os.environ.get("CLOUDINARY_URL"):
        res = cloudinary.uploader.upload(file_storage, folder=f"campusshelf/{subfolder}")
        return res["secure_url"]

    # Local storage fallback on your PC
    clean_name = secure_filename(file_storage.filename)
    unique_name = f"{int(time.time())}_{clean_name}"
    file_storage.save(os.path.join(app.config["UPLOAD_FOLDER"], subfolder, unique_name))
    return f"{subfolder}/{unique_name}"


def img_url(path):
    """Returns direct URL for Cloudinary images or /static/uploads/... for local seeded .jpgs."""
    if not path:
        return ""
    if path.startswith("http"):
        return path
    return url_for("static", filename="uploads/" + path)


def notify(user_id, message, link="/dashboard"):
    db.session.add(Notification(user_id=user_id, message=message, link=link))


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_admin:
            abort(403)
        return f(*args, **kwargs)
    return decorated


@app.context_processor
def inject_globals():
    unread = 0
    if current_user.is_authenticated:
        unread = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
    return dict(unread_count=unread, categories=CATEGORIES, img_url=img_url)


# ---------------- HOME & COMMUNITY ----------------
@app.route("/")
def index():
    stats = {
        "shared_items": ShareItem.query.count(),
        "completed_borrows": BorrowRequest.query.filter_by(status="returned").count(),
        "reunited_items": LostFoundItem.query.filter_by(status="resolved").count(),
        "moved_to_shelf": LostFoundItem.query.filter_by(status="moved_to_shelf").count(),
        "members": User.query.filter_by(is_admin=False).count(),
    }
    top_trusted = (
        User.query.filter_by(is_admin=False)
        .order_by(User.trust_points.desc())
        .limit(4)
        .all()
    )
    recent_lf = LostFoundItem.query.filter_by(status="open").order_by(LostFoundItem.created_at.desc()).limit(3).all()
    recent_share = ShareItem.query.order_by(ShareItem.created_at.desc()).limit(6).all()
    return render_template("index.html", stats=stats, top_trusted=top_trusted, recent_lf=recent_lf, recent_share=recent_share)


# ---------------- AUTH ----------------
@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        roll_number = request.form.get("roll_number", "").strip()
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")

        if User.query.filter_by(email=email).first():
            flash("Email already registered. Please log in.", "danger")
            return redirect(url_for("register"))

        user = User(
            name=name,
            email=email,
            roll_number=roll_number,
            phone=phone,
            password_hash=generate_password_hash(password),
        )
        db.session.add(user)
        db.session.commit()
        login_user(user)
        flash("Welcome to CampusShelf! You start with 50 Trust Points.", "success")
        return redirect(url_for("dashboard"))

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        user = User.query.filter_by(email=email).first()

        if not user or not check_password_hash(user.password_hash, password):
            flash("Invalid email or password.", "danger")
            return redirect(url_for("login"))

        if not user.is_active_account:
            flash("Your account has been deactivated by an Admin.", "danger")
            return redirect(url_for("login"))

        login_user(user)
        flash(f"Welcome back, {user.name}!", "success")
        return redirect(url_for("admin_panel" if user.is_admin else "dashboard"))

    return render_template("login.html")


@app.route("/logout")
@login_required
def logout():
    logout_user()
    flash("Logged out successfully.", "info")
    return redirect(url_for("index"))


# ---------------- LOST & FOUND ----------------
@app.route("/lost-found", methods=["GET", "POST"])
def lost_found():
    if request.method == "POST":
        if not current_user.is_authenticated:
            flash("Please log in to report an item.", "warning")
            return redirect(url_for("login"))

        img = save_upload(request.files.get("image"), "lostfound")
        item = LostFoundItem(
            title=request.form.get("title", "").strip(),
            description=request.form.get("description", "").strip(),
            category=request.form.get("category", "Other"),
            location=request.form.get("location", "").strip(),
            date_occurred=request.form.get("date_occurred", "").strip(),
            item_type=request.form.get("item_type", "lost"),
            image_filename=img,
            user_id=current_user.id,
        )
        db.session.add(item)
        db.session.commit()
        flash("Lost & Found post published!", "success")
        return redirect(url_for("lf_detail", item_id=item.id))

    q = request.args.get("q", "").strip().lower()
    item_type = request.args.get("type", "all")
    category = request.args.get("category", "all")

    query = LostFoundItem.query.filter(LostFoundItem.status != "moved_to_shelf")
    if item_type in ("lost", "found"):
        query = query.filter_by(item_type=item_type)
    if category != "all":
        query = query.filter_by(category=category)

    items = query.order_by(LostFoundItem.created_at.desc()).all()
    if q:
        items = [i for i in items if q in i.title.lower() or q in i.description.lower() or q in i.location.lower()]

    return render_template("lost_found.html", items=items, q=q, selected_type=item_type, selected_cat=category)


@app.route("/lost-found/<int:item_id>")
def lf_detail(item_id):
    item = LostFoundItem.query.get_or_404(item_id)
    opposite_type = "found" if item.item_type == "lost" else "lost"
    words = {w.lower() for w in item.title.split() if len(w) > 2}

    candidates = LostFoundItem.query.filter_by(item_type=opposite_type, status="open").all()
    possible_matches = [
        c for c in candidates
        if c.category == item.category or any(w in c.title.lower() for w in words)
    ][:3]

    return render_template("lf_detail.html", item=item, possible_matches=possible_matches)


@app.route("/lost-found/<int:item_id>/claim", methods=["POST"])
@login_required
def submit_claim(item_id):
    item = LostFoundItem.query.get_or_404(item_id)
    if item.user_id == current_user.id:
        flash("You cannot claim your own post.", "warning")
        return redirect(url_for("lf_detail", item_id=item_id))

    message = request.form.get("message", "").strip()
    claim = Claim(message=message, item_id=item.id, claimant_id=current_user.id)
    db.session.add(claim)
    notify(item.user_id, f"{current_user.name} submitted a claim on '{item.title}'.", url_for("lf_detail", item_id=item.id))
    db.session.commit()
    flash("Verification claim submitted!", "success")
    return redirect(url_for("lf_detail", item_id=item_id))


@app.route("/claim/<int:claim_id>/<action>", methods=["POST"])
@login_required
def handle_claim(claim_id, action):
    claim = Claim.query.get_or_404(claim_id)
    item = claim.item
    if item.user_id != current_user.id and not current_user.is_admin:
        abort(403)

    if action == "approve":
        claim.status = "approved"
        item.status = "resolved"
        for other in item.claims:
            if other.id != claim.id and other.status == "pending":
                other.status = "rejected"

        helper = item.poster if item.item_type == "found" else claim.claimant
        helper.trust_points += 15
        notify(claim.claimant_id, f"Your claim for '{item.title}' was APPROVED!", url_for("lf_detail", item_id=item.id))
        flash("Claim approved! Item marked resolved and +15 Trust Points awarded.", "success")
    elif action == "reject":
        claim.status = "rejected"
        notify(claim.claimant_id, f"Your claim for '{item.title}' was rejected.", url_for("lf_detail", item_id=item.id))
        flash("Claim rejected.", "info")

    db.session.commit()
    return redirect(url_for("lf_detail", item_id=item.id))


@app.route("/lost-found/<int:item_id>/delete", methods=["POST"])
@login_required
def delete_lf(item_id):
    item = LostFoundItem.query.get_or_404(item_id)
    if item.user_id != current_user.id and not current_user.is_admin:
        abort(403)
    db.session.delete(item)
    db.session.commit()
    flash("Post deleted.", "info")
    return redirect(url_for("lost_found"))


# ---------------- SHARESHELF (BORROW & LEND) ----------------
@app.route("/shareshelf", methods=["GET", "POST"])
def shareshelf():
    if request.method == "POST":
        if not current_user.is_authenticated:
            flash("Please log in to share an item.", "warning")
            return redirect(url_for("login"))

        img = save_upload(request.files.get("image"), "shareshelf")
        item = ShareItem(
            title=request.form.get("title", "").strip(),
            description=request.form.get("description", "").strip(),
            category=request.form.get("category", "Other"),
            condition=request.form.get("condition", "Good"),
            image_filename=img,
            owner_id=current_user.id,
        )
        db.session.add(item)
        current_user.trust_points += 5
        db.session.commit()
        flash("Item listed on ShareShelf (+5 Trust Points)!", "success")
        return redirect(url_for("share_detail", item_id=item.id))

    q = request.args.get("q", "").strip().lower()
    category = request.args.get("category", "all")
    status = request.args.get("status", "all")

    query = ShareItem.query
    if category != "all":
        query = query.filter_by(category=category)
    if status in ("available", "borrowed"):
        query = query.filter_by(status=status)

    items = query.order_by(ShareItem.created_at.desc()).all()
    if q:
        items = [i for i in items if q in i.title.lower() or q in i.description.lower()]

    return render_template("shareshelf.html", items=items, q=q, selected_cat=category, selected_status=status)


@app.route("/shareshelf/<int:item_id>")
def share_detail(item_id):
    item = ShareItem.query.get_or_404(item_id)
    return render_template("share_detail.html", item=item)


@app.route("/shareshelf/<int:item_id>/borrow", methods=["POST"])
@login_required
def request_borrow(item_id):
    item = ShareItem.query.get_or_404(item_id)
    if item.owner_id == current_user.id:
        flash("You already own this item.", "warning")
        return redirect(url_for("share_detail", item_id=item_id))
    if item.status != "available":
        flash("This item is currently borrowed.", "warning")
        return redirect(url_for("share_detail", item_id=item_id))

    days = int(request.form.get("borrow_days", 3))
    note = request.form.get("note", "").strip()
    req = BorrowRequest(borrow_days=days, note=note, item_id=item.id, borrower_id=current_user.id)
    db.session.add(req)
    notify(item.owner_id, f"{current_user.name} requested to borrow '{item.title}' for {days} days.", url_for("share_detail", item_id=item.id))
    db.session.commit()
    flash("Borrow request sent!", "success")
    return redirect(url_for("share_detail", item_id=item_id))


@app.route("/borrow/<int:req_id>/<action>", methods=["POST"])
@login_required
def handle_borrow(req_id, action):
    req = BorrowRequest.query.get_or_404(req_id)
    item = req.item
    if item.owner_id != current_user.id and not current_user.is_admin:
        abort(403)

    if action == "approve" and item.status == "available":
        req.status = "approved"
        item.status = "borrowed"
        for other in item.borrow_requests:
            if other.id != req.id and other.status == "pending":
                other.status = "rejected"
        notify(req.borrower_id, f"Your borrow request for '{item.title}' was APPROVED!", url_for("share_detail", item_id=item.id))
        flash("Borrow request approved!", "success")
    elif action == "reject":
        req.status = "rejected"
        notify(req.borrower_id, f"Your borrow request for '{item.title}' was declined.", url_for("share_detail", item_id=item.id))
        flash("Borrow request rejected.", "info")
    elif action == "return":
        req.status = "returned"
        item.status = "available"
        item.owner.trust_points += 10
        req.borrower.trust_points += 10
        notify(req.borrower_id, f"'{item.title}' marked returned! +10 Trust Points earned.", url_for("share_detail", item_id=item.id))
        flash("Item marked returned! Both users earned +10 Trust Points.", "success")

    db.session.commit()
    return redirect(url_for("share_detail", item_id=item.id))


@app.route("/shareshelf/<int:item_id>/review", methods=["POST"])
@login_required
def add_review(item_id):
    item = ShareItem.query.get_or_404(item_id)
    rating = max(1, min(5, int(request.form.get("rating", 5))))
    comment = request.form.get("comment", "").strip()

    review = Review(rating=rating, comment=comment, item_id=item.id, reviewer_id=current_user.id)
    item.owner.rating_sum += rating
    item.owner.rating_count += 1
    db.session.add(review)
    notify(item.owner_id, f"{current_user.name} left a {rating}★ review on '{item.title}'.", url_for("share_detail", item_id=item.id))
    db.session.commit()
    flash("Review added! Owner's Trust Rating updated.", "success")
    return redirect(url_for("share_detail", item_id=item_id))


@app.route("/shareshelf/<int:item_id>/delete", methods=["POST"])
@login_required
def delete_share(item_id):
    item = ShareItem.query.get_or_404(item_id)
    if item.owner_id != current_user.id and not current_user.is_admin:
        abort(403)
    db.session.delete(item)
    db.session.commit()
    flash("ShareShelf item deleted.", "info")
    return redirect(url_for("shareshelf"))


# ---------------- DASHBOARD & ADMIN ----------------
@app.route("/dashboard")
@login_required
def dashboard():
    my_lf = LostFoundItem.query.filter_by(user_id=current_user.id).order_by(LostFoundItem.created_at.desc()).all()
    my_claims = Claim.query.filter_by(claimant_id=current_user.id).order_by(Claim.created_at.desc()).all()
    my_shares = ShareItem.query.filter_by(owner_id=current_user.id).order_by(ShareItem.created_at.desc()).all()
    my_borrows = BorrowRequest.query.filter_by(borrower_id=current_user.id).order_by(BorrowRequest.created_at.desc()).all()
    notifications = Notification.query.filter_by(user_id=current_user.id).order_by(Notification.created_at.desc()).limit(10).all()
    return render_template("dashboard.html", my_lf=my_lf, my_claims=my_claims, my_shares=my_shares, my_borrows=my_borrows, notifications=notifications)


@app.route("/notifications/read-all", methods=["POST"])
@login_required
def mark_notifications_read():
    Notification.query.filter_by(user_id=current_user.id, is_read=False).update({"is_read": True})
    db.session.commit()
    return redirect(url_for("dashboard"))


@app.route("/admin")
@login_required
@admin_required
def admin_panel():
    unclaimed_found = LostFoundItem.query.filter_by(item_type="found", status="open").order_by(LostFoundItem.created_at.asc()).all()
    users = User.query.order_by(User.created_at.desc()).all()
    all_lf = LostFoundItem.query.order_by(LostFoundItem.created_at.desc()).all()
    all_shares = ShareItem.query.order_by(ShareItem.created_at.desc()).all()
    return render_template("admin.html", unclaimed_found=unclaimed_found, users=users, all_lf=all_lf, all_shares=all_shares)


@app.route("/admin/move-to-shelf/<int:item_id>", methods=["POST"])
@login_required
@admin_required
def move_to_shelf(item_id):
    lf_item = LostFoundItem.query.get_or_404(item_id)
    if lf_item.item_type != "found" or lf_item.status != "open":
        flash("Only open Found items can be moved to ShareShelf.", "warning")
        return redirect(url_for("admin_panel"))

    new_share = ShareItem(
        title=lf_item.title,
        description=f"[Community Unclaimed Donation] Originally found at {lf_item.location}. {lf_item.description}",
        category=lf_item.category,
        condition="Good",
        is_community_donated=True,
        image_filename=lf_item.image_filename,
        owner_id=current_user.id,
    )
    lf_item.status = "moved_to_shelf"
    lf_item.poster.trust_points += 10
    db.session.add(new_share)
    notify(lf_item.user_id, f"Your unclaimed found item '{lf_item.title}' was moved to ShareShelf (+10 Trust Points)!", url_for("shareshelf"))
    db.session.commit()
    flash(f"'{lf_item.title}' moved from Lost & Found to ShareShelf!", "success")
    return redirect(url_for("admin_panel"))


@app.route("/admin/user/<int:user_id>/toggle", methods=["POST"])
@login_required
@admin_required
def toggle_user(user_id):
    user = User.query.get_or_404(user_id)
    if user.is_admin:
        flash("Cannot deactivate an admin account.", "warning")
        return redirect(url_for("admin_panel"))
    user.is_active_account = not user.is_active_account
    db.session.commit()
    flash(f"Updated account status for {user.name}.", "info")
    return redirect(url_for("admin_panel"))


# ---------------- SEED DEMO DATA ----------------
def seed_demo_data():
    if User.query.first():
        return

    admin = User(
        name="Campus Admin", email="admin@college.edu", roll_number="ADMIN-01",
        phone="9800000000", password_hash=generate_password_hash("admin123"),
        is_admin=True, trust_points=100
    )
    reeva = User(
        name="Reeva", email="reeva@college.edu", roll_number="2409301015",
        phone="9811112222", password_hash=generate_password_hash("pass123"),
        trust_points=95, rating_sum=19.6, rating_count=4
    )
    akshat = User(
        name="Akshat", email="akshat@college.edu", roll_number="24093010151",
        phone="9822223333", password_hash=generate_password_hash("pass123"),
        trust_points=85, rating_sum=14.4, rating_count=3
    )
    db.session.add_all([admin, reeva, akshat])
    db.session.commit()

    share_items = [
        ShareItem(title="Introduction to Algorithms (CLRS) 4th Ed", description="Clean hardcover copy available for exam week and DSA prep.", category="Books & Notes", condition="Like New", image_filename="shareshelf/clrs_book.jpg", owner_id=reeva.id),
        ShareItem(title="White Lab Coat (Size M) + Safety Goggles", description="Freshly washed cotton lab coat with protective chemistry goggles.", category="Lab Gear", condition="Good", image_filename="shareshelf/lab_coat.jpg", owner_id=akshat.id),
        ShareItem(title="65W USB-C Fast Laptop Charger", description="Works with Dell, HP, Lenovo, and MacBook USB-C laptops.", category="Electronics", condition="Like New", image_filename="shareshelf/usb_charger.jpg", owner_id=reeva.id),
        ShareItem(title="Arduino Uno R3 + Breadboard Sensor Kit", description="Includes ultrasonic sensor, jumper wires, LEDs, and USB cable.", category="Electronics", condition="Like New", image_filename="shareshelf/arduino_kit.jpg", owner_id=akshat.id),
        ShareItem(title="Sony Wireless Noise-Isolating Headphones", description="Great for quiet library coding sessions; 30hr battery.", category="Electronics", condition="Good", image_filename="shareshelf/headphones.jpg", owner_id=reeva.id),
        ShareItem(title="Mini Drafter & Engineering Drawing Set", description="Complete metal drafter with compass box for 1st-year ED sheets.", category="Lab Gear", condition="Good", image_filename="shareshelf/drafter.jpg", owner_id=akshat.id),
        ShareItem(title="20,000mAh Fast Charging Power Bank", description="Dual USB + Type-C output, handy during full-day hackathons.", category="Electronics", condition="Like New", image_filename="shareshelf/power_bank.jpg", owner_id=reeva.id),
        ShareItem(title="GATE CSE Complete Notes & PYQ Book Set", description="5 spiral-bound modules covering OS, DBMS, CN, and TOC.", category="Books & Notes", condition="Good", image_filename="shareshelf/gate_books.jpg", owner_id=akshat.id),
        ShareItem(title="Compact RGB Mechanical Keyboard", description="Tactile 65% wireless/wired keyboard for coding marathons.", category="Electronics", condition="Like New", image_filename="shareshelf/keyboard.jpg", owner_id=reeva.id),
        ShareItem(title="Casio fx-CG50 Graphing Calculator", description="Color display graphing calculator for Calculus & Probability exams.", category="Electronics", condition="Like New", image_filename="shareshelf/graphing_calc.jpg", owner_id=akshat.id),
        ShareItem(title="Adjustable Phone Tripod & Mic Mount", description="Perfect for recording college assignment videos and reels.", category="Accessories", condition="Good", image_filename="shareshelf/tripod.jpg", owner_id=reeva.id),
    ]

    lf_items = [
        LostFoundItem(title="Casio fx-991EX Scientific Calculator", description="Black Casio calculator with a small blue sticker on the back cover.", category="Electronics", location="Block B Room 204", date_occurred="2026-03-10", item_type="found", status="open", image_filename="lostfound/casio_found.jpg", user_id=akshat.id),
        LostFoundItem(title="Lost Black Casio Calculator", description="Left my scientific calculator after Mathematics exam in Block B.", category="Electronics", location="Block B", date_occurred="2026-03-10", item_type="lost", status="open", image_filename="lostfound/casio_lost.jpg", user_id=reeva.id),
        LostFoundItem(title="Found Navy Blue Compact Umbrella", description="Unclaimed umbrella left near the Central Library entrance desk.", category="Accessories", location="Central Library", date_occurred="2026-02-15", item_type="found", status="open", image_filename="lostfound/umbrella.jpg", user_id=reeva.id),
        LostFoundItem(title="Lost Blue Insulated Steel Bottle", description="Matte blue Milton bottle with a Geeta University sticker.", category="Other", location="Main Canteen", date_occurred="2026-03-12", item_type="lost", status="open", image_filename="lostfound/water_bottle.jpg", user_id=akshat.id),
        LostFoundItem(title="Found Hostel Room Keychain (B-214)", description="Two brass keys attached to a red lanyard found near Hostel Gate.", category="ID & Keys", location="Hostel Gate", date_occurred="2026-03-11", item_type="found", status="open", image_filename="lostfound/keys.jpg", user_id=reeva.id),
        LostFoundItem(title="Lost Student ID Card Holder", description="Transparent ID card holder lost near the Auditorium stairs.", category="ID & Keys", location="Main Auditorium", date_occurred="2026-03-09", item_type="lost", status="open", image_filename="lostfound/id_card.jpg", user_id=akshat.id),
    ]

    db.session.add_all(share_items + lf_items)
    db.session.commit()

    sample_borrow = BorrowRequest(borrow_days=3, note="Needed for DSA lab exam", status="returned", item_id=share_items[0].id, borrower_id=akshat.id)
    sample_review = Review(rating=5, comment="Super clean book and Reeva handed it over right on time!", item_id=share_items[0].id, reviewer_id=akshat.id)
    db.session.add_all([sample_borrow, sample_review])
    notify(reeva.id, "Akshat left a 5★ review on 'Introduction to Algorithms (CLRS) 4th Ed'.", f"/shareshelf/{share_items[0].id}")
    db.session.commit()


with app.app_context():
    try:
        db.create_all()
        seed_demo_data()
    except Exception as e:
        print("DB init note:", e)


if __name__ == "__main__":
    app.run(debug=True)