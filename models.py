from datetime import datetime, timezone
from flask_sqlalchemy import SQLAlchemy
from flask_login import UserMixin

db = SQLAlchemy()


def utc_now():
    return datetime.now(timezone.utc)


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    roll_number = db.Column(db.String(40), nullable=False)
    phone = db.Column(db.String(20), nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    is_admin = db.Column(db.Boolean, default=False)
    is_active_account = db.Column(db.Boolean, default=True)

    # Shared Trust Score across Lost & Found + ShareShelf
    trust_points = db.Column(db.Integer, default=50)
    rating_sum = db.Column(db.Float, default=5.0)
    rating_count = db.Column(db.Integer, default=1)
    created_at = db.Column(db.DateTime, default=utc_now)

    @property
    def is_active(self):
        return self.is_active_account

    @property
    def trust_rating(self):
        return round(self.rating_sum / max(self.rating_count, 1), 1)


class LostFoundItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=False)
    category = db.Column(db.String(50), nullable=False)
    location = db.Column(db.String(120), nullable=False)
    date_occurred = db.Column(db.String(30), nullable=False)
    item_type = db.Column(db.String(10), nullable=False)  # 'lost' or 'found'
    status = db.Column(db.String(20), default="open")     # 'open', 'resolved', 'moved_to_shelf'
    image_filename = db.Column(db.String(200), nullable=True)
    created_at = db.Column(db.DateTime, default=utc_now)

    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    poster = db.relationship("User", backref="lost_found_items")
    claims = db.relationship("Claim", backref="item", cascade="all, delete-orphan")


class Claim(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    message = db.Column(db.Text, nullable=False)
    status = db.Column(db.String(20), default="pending")  # 'pending', 'approved', 'rejected'
    created_at = db.Column(db.DateTime, default=utc_now)

    item_id = db.Column(db.Integer, db.ForeignKey("lost_found_item.id"), nullable=False)
    claimant_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    claimant = db.relationship("User", foreign_keys=[claimant_id])


class ShareItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, nullable=False)
    category = db.Column(db.String(50), nullable=False)
    condition = db.Column(db.String(30), default="Good")
    status = db.Column(db.String(20), default="available")  # 'available', 'borrowed'
    is_community_donated = db.Column(db.Boolean, default=False)
    image_filename = db.Column(db.String(200), nullable=True)
    created_at = db.Column(db.DateTime, default=utc_now)

    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    owner = db.relationship("User", backref="share_items")
    borrow_requests = db.relationship("BorrowRequest", backref="item", cascade="all, delete-orphan")
    reviews = db.relationship("Review", backref="item", cascade="all, delete-orphan")


class BorrowRequest(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    borrow_days = db.Column(db.Integer, default=3)
    note = db.Column(db.Text, default="")
    status = db.Column(db.String(20), default="pending")  # 'pending', 'approved', 'rejected', 'returned'
    created_at = db.Column(db.DateTime, default=utc_now)

    item_id = db.Column(db.Integer, db.ForeignKey("share_item.id"), nullable=False)
    borrower_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    borrower = db.relationship("User", foreign_keys=[borrower_id])


class Review(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    rating = db.Column(db.Integer, nullable=False)
    comment = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=utc_now)

    item_id = db.Column(db.Integer, db.ForeignKey("share_item.id"), nullable=False)
    reviewer_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    reviewer = db.relationship("User", foreign_keys=[reviewer_id])


class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    message = db.Column(db.String(255), nullable=False)
    link = db.Column(db.String(200), default="/dashboard")
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=utc_now)

    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)