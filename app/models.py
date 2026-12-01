from datetime import datetime, timedelta
from flask_login import UserMixin
from werkzeug.security import check_password_hash,generate_password_hash
from app import db,login_manager
class User(UserMixin,db.Model):
 staff_only=db.Column(db.Boolean,nullable=False,default=False,server_default="false")
 id=db.Column(db.Integer,primary_key=True); full_name=db.Column(db.String(120),nullable=False); email=db.Column(db.String(180),unique=True,nullable=False,index=True); password_hash=db.Column(db.String(255),nullable=False); created_at=db.Column(db.DateTime,default=datetime.utcnow,nullable=False); email_verified_at=db.Column(db.DateTime); verification_sent_at=db.Column(db.DateTime); role=db.Column(db.String(20),nullable=False,default="user"); admin_enabled=db.Column(db.Boolean,nullable=False,default=False,server_default="false"); admin_auth_version=db.Column(db.Integer,nullable=False,default=0,server_default="0"); suspended_at=db.Column(db.DateTime); last_activity_at=db.Column(db.DateTime)
 businesses=db.relationship("Business",backref="owner",lazy=True,cascade="all, delete-orphan")
 def set_password(self,p): self.password_hash=generate_password_hash(p)
 def check_password(self,p): return check_password_hash(self.password_hash,p)
class Business(db.Model):
 logo_key=db.Column(db.String(200))
 notifications=db.relationship("Notification",cascade="all, delete-orphan",passive_deletes=True)
 id=db.Column(db.Integer,primary_key=True); user_id=db.Column(db.Integer,db.ForeignKey("user.id"),nullable=False,index=True); name=db.Column(db.String(140),nullable=False); created_at=db.Column(db.DateTime,default=datetime.utcnow,nullable=False)
 subscription_plan=db.Column(db.String(20),nullable=False,default="starter")
 subscription_status=db.Column(db.String(20),nullable=False,default="inactive")
 trial_started_at=db.Column(db.DateTime,nullable=False,default=datetime.utcnow)
 trial_ends_at=db.Column(db.DateTime,nullable=False,default=lambda: datetime.utcnow()+timedelta(days=14))
 subscription_ends_at=db.Column(db.DateTime); suspended_at=db.Column(db.DateTime)
 products=db.relationship("Product",backref="business",cascade="all, delete-orphan"); sales=db.relationship("Sale",backref="business",cascade="all, delete-orphan"); expenses=db.relationship("Expense",backref="business",cascade="all, delete-orphan"); payments=db.relationship("Payment",backref="business",cascade="all, delete-orphan")
 @property
 def trial_days_remaining(self):
  if self.subscription_status != "trialing" or not self.trial_ends_at: return 0
  remaining=(self.trial_ends_at-datetime.utcnow()).total_seconds()
  return max(0,int((remaining+86399)//86400))
 @property
 def has_write_access(self):
  from flask import current_app
  if current_app.config.get("SUBSCRIPTIONS_ENABLED"):
   from app.subscriptions.entitlements import effective_access
   return effective_access(self.owner, business=self).can_write
  if self.subscription_status == "active":
   return not self.subscription_ends_at or self.subscription_ends_at > datetime.utcnow()
  return False
class Product(db.Model):
 # Retained legacy storage: no business workflow reads or writes this column.
 barcode=db.Column(db.String(80))
 id=db.Column(db.Integer,primary_key=True); business_id=db.Column(db.Integer,db.ForeignKey("business.id"),nullable=False,index=True); name=db.Column(db.String(140),nullable=False); sku=db.Column(db.String(60)); category=db.Column(db.String(80)); buying_price=db.Column(db.Numeric(12,2),nullable=False,default=0); selling_price=db.Column(db.Numeric(12,2),nullable=False,default=0); stock_quantity=db.Column(db.Integer,nullable=False,default=0); minimum_stock_level=db.Column(db.Integer,nullable=False,default=0); supplier_name=db.Column(db.String(140)); unit=db.Column(db.String(30),nullable=False,default="unit"); description=db.Column(db.String(500)); active=db.Column(db.Boolean,nullable=False,default=True); opening_quantity=db.Column(db.Integer,nullable=False,default=0); supplier_lead_time=db.Column(db.Integer,nullable=False,default=2); safety_stock=db.Column(db.Integer,nullable=False,default=0); created_at=db.Column(db.DateTime,default=datetime.utcnow,nullable=False); updated_at=db.Column(db.DateTime,default=datetime.utcnow,onupdate=datetime.utcnow,nullable=False)
 __table_args__=(db.UniqueConstraint("business_id","sku",name="uq_product_business_sku"), db.UniqueConstraint("business_id","barcode",name="uq_product_business_barcode"), db.Index("ix_product_business_active_name", "business_id", "active", "name"), db.Index("ix_product_business_active_category", "business_id", "active", "category"))
 @property
 def is_low_stock(self): return self.stock_quantity<=self.minimum_stock_level
 @property
 def stock_status(self):
  return "Out of stock" if self.stock_quantity==0 else "Low stock" if self.is_low_stock else "In stock"
class Sale(db.Model):
 id=db.Column(db.Integer,primary_key=True)
 business_id=db.Column(db.Integer,db.ForeignKey("business.id"),nullable=False,index=True)
 # Legacy line columns remain nullable so existing records and migrations remain valid.
 product_id=db.Column(db.Integer,db.ForeignKey("product.id"))
 quantity=db.Column(db.Integer)
 unit_price=db.Column(db.Numeric(12,2))
 unit_cost=db.Column(db.Numeric(12,2))
 sold_at=db.Column(db.DateTime,default=datetime.utcnow,nullable=False,index=True)
 payment_method=db.Column(db.String(20),nullable=False,default="Other")
 note=db.Column(db.String(500))
 voided_at=db.Column(db.DateTime)
 void_reason=db.Column(db.String(300))
 items=db.relationship("SaleItem",backref="sale",cascade="all, delete-orphan",lazy="select")
 @property
 def total(self): return sum((item.subtotal for item in self.items),0)
 @property
 def cost(self): return sum((item.cost for item in self.items),0)
 @property
 def profit(self): return self.total-self.cost
 @property
 def units(self): return sum(item.quantity for item in self.items)
 @property
 def product(self):
  return self.items[0].product if self.items else None

class SaleItem(db.Model):
 id=db.Column(db.Integer,primary_key=True)
 sale_id=db.Column(db.Integer,db.ForeignKey("sale.id"),nullable=False,index=True)
 product_id=db.Column(db.Integer,db.ForeignKey("product.id"),nullable=False,index=True)
 quantity=db.Column(db.Integer,nullable=False)
 unit_price=db.Column(db.Numeric(12,2),nullable=False)
 unit_cost=db.Column(db.Numeric(12,2),nullable=False)
 product=db.relationship("Product")
 @property
 def subtotal(self): return self.quantity*self.unit_price
 @property
 def cost(self): return self.quantity*self.unit_cost
 @property
 def profit(self): return self.subtotal-self.cost

class StockMovement(db.Model):
 id=db.Column(db.Integer,primary_key=True)
 business_id=db.Column(db.Integer,db.ForeignKey("business.id"),nullable=False,index=True)
 product_id=db.Column(db.Integer,db.ForeignKey("product.id"),nullable=False,index=True)
 kind=db.Column(db.String(30),nullable=False)
 quantity_change=db.Column(db.Integer,nullable=False)
 reason=db.Column(db.String(100))
 note=db.Column(db.String(500))
 sale_id=db.Column(db.Integer,db.ForeignKey("sale.id"))
 restock_id=db.Column(db.Integer,db.ForeignKey("restock.id"))
 occurred_at=db.Column(db.DateTime,default=datetime.utcnow,nullable=False,index=True)
 product=db.relationship("Product")
class Restock(db.Model):
 id=db.Column(db.Integer,primary_key=True)
 business_id=db.Column(db.Integer,db.ForeignKey("business.id"),nullable=False,index=True)
 product_id=db.Column(db.Integer,db.ForeignKey("product.id"),nullable=False)
 quantity=db.Column(db.Integer,nullable=False)
 unit_cost=db.Column(db.Numeric(12,2),nullable=False)
 supplier=db.Column(db.String(140))
 note=db.Column(db.String(500))
 batch_id=db.Column(db.String(36),index=True)
 received_at=db.Column(db.DateTime,default=datetime.utcnow,nullable=False)
 product=db.relationship("Product")
 @property
 def total(self): return self.quantity*self.unit_cost

class Expense(db.Model):
 id=db.Column(db.Integer,primary_key=True); business_id=db.Column(db.Integer,db.ForeignKey("business.id"),nullable=False,index=True); description=db.Column(db.String(180),nullable=False); amount=db.Column(db.Numeric(12,2),nullable=False); spent_at=db.Column(db.DateTime,default=datetime.utcnow,nullable=False,index=True); category=db.Column(db.String(80),nullable=False,default="Miscellaneous"); note=db.Column(db.String(500)); voided_at=db.Column(db.DateTime); void_reason=db.Column(db.String(300))
class AuditLog(db.Model):
 id=db.Column(db.Integer,primary_key=True)
 actor_id=db.Column(db.Integer,db.ForeignKey("user.id"),index=True)
 business_id=db.Column(db.Integer,db.ForeignKey("business.id"),index=True)
 action=db.Column(db.String(50),nullable=False,index=True)
 description=db.Column(db.String(300),nullable=False)
 target_type=db.Column(db.String(40))
 target_id=db.Column(db.Integer)
 ip_address=db.Column(db.String(45))
 created_at=db.Column(db.DateTime,default=datetime.utcnow,nullable=False,index=True)
 actor=db.relationship("User")
 business=db.relationship("Business")

class AdminLoginAttempt(db.Model):
 id=db.Column(db.Integer,primary_key=True)
 identifier=db.Column(db.String(64),nullable=False,index=True)
 attempted_at=db.Column(db.DateTime,default=datetime.utcnow,nullable=False,index=True)

class AdminAuthenticator(db.Model):
 user_id=db.Column(db.Integer,db.ForeignKey("user.id",ondelete="CASCADE"),primary_key=True)
 encrypted_secret=db.Column(db.LargeBinary,nullable=False)
 enabled_at=db.Column(db.DateTime)
 last_step=db.Column(db.BigInteger,nullable=False,default=-1)
 recovery_digests=db.Column(db.JSON,nullable=False,default=list)
 challenge_digest=db.Column(db.String(64))
 challenge_expires_at=db.Column(db.DateTime)


class AdminPasswordReset(db.Model):
 id=db.Column(db.Integer,primary_key=True)
 user_id=db.Column(db.Integer,db.ForeignKey("user.id"),nullable=False,index=True)
 token_digest=db.Column(db.String(64),nullable=False,unique=True)
 expires_at=db.Column(db.DateTime,nullable=False)
 used_at=db.Column(db.DateTime)
 created_at=db.Column(db.DateTime,default=datetime.utcnow,nullable=False)
 user=db.relationship("User")

class Payment(db.Model):
 user_id=db.Column(db.Integer,db.ForeignKey("user.id"),index=True)
 subscription_id=db.Column(db.Integer,db.ForeignKey("recurring_subscription.id"),index=True)
 plan_code=db.Column(db.String(20))
 billing_interval=db.Column(db.String(10))
 id=db.Column(db.Integer,primary_key=True)
 business_id=db.Column(db.Integer,db.ForeignKey("business.id"),nullable=True,index=True)
 customer_email=db.Column(db.String(180),nullable=False,index=True)
 claim_token=db.Column(db.String(120),unique=True,index=True)
 reference=db.Column(db.String(100),unique=True,nullable=False,index=True)
 provider=db.Column(db.String(30),nullable=False,default="paystack")
 product=db.Column(db.String(40),nullable=False,default="lifetime")
 amount_kobo=db.Column(db.Integer,nullable=False)
 currency=db.Column(db.String(3),nullable=False,default="NGN")
 status=db.Column(db.String(20),nullable=False,default="initialized",index=True)
 paid_at=db.Column(db.DateTime)
 receipt_email_claimed_at=db.Column(db.DateTime)
 receipt_email_sent_at=db.Column(db.DateTime)
 created_at=db.Column(db.DateTime,default=datetime.utcnow,nullable=False)
class AccountBilling(db.Model):
 user_id=db.Column(db.Integer,db.ForeignKey("user.id"),primary_key=True)
 trial_eligible=db.Column(db.Boolean,nullable=False,default=False,server_default="false")
 trial_started_at=db.Column(db.DateTime)
 trial_ends_at=db.Column(db.DateTime)
 legacy_payment_id=db.Column(db.Integer,db.ForeignKey("payment.id"),unique=True)
 legacy_business_id=db.Column(db.Integer,db.ForeignKey("business.id"))
 legacy_granted_at=db.Column(db.DateTime)
 primary_business_id=db.Column(db.Integer,db.ForeignKey("business.id"))
 created_at=db.Column(db.DateTime,nullable=False,default=datetime.utcnow)

class RecurringSubscription(db.Model):
 id=db.Column(db.Integer,primary_key=True)
 user_id=db.Column(db.Integer,db.ForeignKey("user.id"),nullable=False,index=True)
 business_id=db.Column(db.Integer,db.ForeignKey("business.id"),nullable=False)
 plan_code=db.Column(db.String(20),nullable=False)
 billing_interval=db.Column(db.String(10),nullable=False)
 amount_kobo=db.Column(db.Integer,nullable=False)
 provider_plan_code=db.Column(db.String(80),nullable=False)
 provider_customer_code=db.Column(db.String(80))
 provider_subscription_code=db.Column(db.String(80),unique=True)
 status=db.Column(db.String(30),nullable=False,default="initializing",index=True)
 checkout_reference=db.Column(db.String(100),unique=True)
 checkout_url=db.Column(db.String(500))
 subscription_started_at=db.Column(db.DateTime)
 current_period_start=db.Column(db.DateTime)
 current_period_end=db.Column(db.DateTime)
 next_renewal_at=db.Column(db.DateTime)
 cancel_at_period_end=db.Column(db.Boolean,nullable=False,default=False,server_default="false")
 cancelled_at=db.Column(db.DateTime)
 replacement_of_id=db.Column(db.Integer,db.ForeignKey("recurring_subscription.id"),unique=True)
 starts_at=db.Column(db.DateTime)
 last_event_at=db.Column(db.DateTime)
 created_at=db.Column(db.DateTime,nullable=False,default=datetime.utcnow)

class BillingEvent(db.Model):
 id=db.Column(db.Integer,primary_key=True)
 event_key=db.Column(db.String(180),nullable=False,unique=True)
 user_id=db.Column(db.Integer,db.ForeignKey("user.id"),nullable=False,index=True)
 subscription_id=db.Column(db.Integer,db.ForeignKey("recurring_subscription.id"))
 kind=db.Column(db.String(40),nullable=False)
 message=db.Column(db.String(500),nullable=False)
 email_claimed_at=db.Column(db.DateTime)
 email_sent_at=db.Column(db.DateTime)
 created_at=db.Column(db.DateTime,nullable=False,default=datetime.utcnow)

@login_manager.user_loader
def load_user(i): return db.session.get(User,int(i))


class SocialIdentity(db.Model):
    """Stable provider subject; no OAuth tokens are retained."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    provider = db.Column(db.String(16), nullable=False)
    provider_subject = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    user = db.relationship("User", backref=db.backref("social_identities", cascade="all, delete-orphan"))
    __table_args__ = (
        db.UniqueConstraint("provider", "provider_subject", name="uq_social_provider_subject"),
        db.UniqueConstraint("user_id", "provider", name="uq_social_user_provider"),
        db.CheckConstraint("provider IN ('google', 'apple')", name="ck_social_provider"),
    )


class Notification(db.Model):
    """Business activity history, committed alongside the originating operation."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='CASCADE'), nullable=False)
    business_id = db.Column(db.Integer, db.ForeignKey('business.id', ondelete='CASCADE'), nullable=False)
    kind = db.Column(db.String(40), nullable=False)
    title = db.Column(db.String(140), nullable=False)
    body = db.Column(db.String(700), nullable=False)
    resource_id = db.Column(db.Integer)
    event_key = db.Column(db.String(180), nullable=False, unique=True)
    read_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    __table_args__ = (
        db.Index('ix_notification_owner_business_read', 'user_id', 'business_id', 'read_at'),
        db.Index('ix_notification_business_created', 'business_id', 'created_at', 'id'),
    )


class NotificationPreference(db.Model):
    """Existing business-scoped optional alerts; stock warnings remain enabled."""
    business_id = db.Column(db.Integer, db.ForeignKey('business.id', ondelete='CASCADE'), primary_key=True)
    low_stock_email = db.Column(db.Boolean, nullable=False, default=True, server_default='true')
    out_of_stock_email = db.Column(db.Boolean, nullable=False, default=True, server_default='true')

    product_added = db.Column(db.Boolean, nullable=False, default=True, server_default='true')
    sales = db.Column(db.Boolean, nullable=False, default=True, server_default='true')
    restocking = db.Column(db.Boolean, nullable=False, default=True, server_default='true')
    daily_summary_email = db.Column(db.Boolean, nullable=False, default=False, server_default='false')
    weekly_summary_email = db.Column(db.Boolean, nullable=False, default=False, server_default='false')


class StagingEmailTestRun(db.Model):
    """Durable authorization record for one bounded Staging email test run.

    Run identity and lifecycle timestamps are database-immutable. Revocation is
    one-way; expired and revoked rows are retained as permanent audit history.
    """
    __tablename__ = 'staging_email_test_runs'

    run_id = db.Column(db.String(32), primary_key=True)
    started_at = db.Column(db.DateTime(timezone=True), nullable=False)
    expires_at = db.Column(db.DateTime(timezone=True), nullable=False)
    revoked_at = db.Column(db.DateTime(timezone=True))
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False,
        server_default=db.func.clock_timestamp(),
    )
    outbox_records = db.relationship(
        'EmailOutbox', back_populates='staging_test_run',
        passive_deletes='all',
    )
    __table_args__ = (
        db.CheckConstraint(
            "run_id ~ '^[0-9a-f]{32}
    """Immutable inventory event snapshot; never contains transport credentials."""
    id = db.Column(db.Integer, primary_key=True)
    business_id = db.Column(db.Integer, db.ForeignKey('business.id', ondelete='CASCADE'), nullable=False)
    recipient_user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='CASCADE'), nullable=False)
    recipient_email = db.Column(db.String(180), nullable=False)
    event_type = db.Column(db.String(40), nullable=False)
    event_key = db.Column(db.String(180), nullable=False, unique=True)
    subject = db.Column(db.String(240), nullable=False)
    template_name = db.Column(db.String(40), nullable=False, default='inventory_alert')
    payload = db.Column(db.JSON, nullable=False)
    status = db.Column(db.String(16), nullable=False, default='pending')
    attempt_count = db.Column(db.Integer, nullable=False, default=0)
    max_attempts = db.Column(db.Integer, nullable=False, default=5)
    next_attempt_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    last_attempt_at = db.Column(db.DateTime)
    claim_token = db.Column(db.String(32))
    claim_expires_at = db.Column(db.DateTime)
    sent_at = db.Column(db.DateTime)
    last_error = db.Column(db.String(80))
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    __table_args__ = (
        db.Index('ix_email_outbox_due', 'status', 'next_attempt_at', 'claim_expires_at'),
        db.Index('ix_email_outbox_staging_test_run', 'staging_test_run_id'),
        db.CheckConstraint("status IN ('pending','processing','sent','retry','failed','suppressed')", name='ck_email_outbox_status'),
        db.CheckConstraint('attempt_count >= 0 AND max_attempts > 0', name='ck_email_outbox_attempts'),
    )

class TransactionSubmission(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    business_id = db.Column(db.Integer, db.ForeignKey('business.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    operation = db.Column(db.String(32), nullable=False)
    key = db.Column(db.String(64), nullable=False)
    payload_hash = db.Column(db.String(64), nullable=False)
    result_reference = db.Column(db.String(120))
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    completed_at = db.Column(db.DateTime)
    __table_args__ = (db.UniqueConstraint('business_id', 'user_id', 'operation', 'key',
                                        name='uq_transaction_submission_scope'),)


class StaffRole(db.Model):
    owner_id = db.Column(db.Integer, db.ForeignKey('user.id'), primary_key=True)
    key = db.Column(db.String(32), primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    permissions = db.Column(db.JSON, nullable=False)
    archived = db.Column(db.Boolean, nullable=False, default=False)


class StaffMembership(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    role = db.Column(db.String(32), nullable=False)
    duty_label = db.Column(db.String(100), nullable=False, default='')
    state = db.Column(db.String(16), nullable=False, default='active')
    grant_event_id = db.Column(db.Integer, nullable=False)
    grant_started_at = db.Column(db.DateTime, nullable=False)
    grant_pro_start = db.Column(db.DateTime, nullable=False)
    grant_subscription_id = db.Column(db.Integer, db.ForeignKey('recurring_subscription.id'), nullable=False)
    access_until = db.Column(db.DateTime, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    revoked_at = db.Column(db.DateTime)
    __table_args__ = (db.UniqueConstraint('owner_id', 'user_id', name='uq_staff_owner_user'),
        db.ForeignKeyConstraint(['owner_id', 'role'], ['staff_role.owner_id', 'staff_role.key'], name='fk_staff_member_owned_role'),
        db.CheckConstraint("state IN ('active','revoked')", name='ck_staff_state'),
        db.CheckConstraint('owner_id <> user_id', name='ck_staff_not_owner'))


class StaffInvitation(db.Model):
    delivery_status = db.Column(db.String(24), nullable=False, default='pending', server_default='pending')
    delivery_attempted_at = db.Column(db.DateTime)
    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    email = db.Column(db.String(180), nullable=False)
    role = db.Column(db.String(32), nullable=False)
    duty_label = db.Column(db.String(100), nullable=False, default='')
    token_digest = db.Column(db.String(64), nullable=False, unique=True)
    state = db.Column(db.String(16), nullable=False, default='pending')
    grant_event_id = db.Column(db.Integer, nullable=False)
    grant_started_at = db.Column(db.DateTime, nullable=False)
    grant_pro_start = db.Column(db.DateTime, nullable=False)
    grant_subscription_id = db.Column(db.Integer, db.ForeignKey('recurring_subscription.id'), nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    accepted_at = db.Column(db.DateTime)
    revoked_at = db.Column(db.DateTime)
    membership_id = db.Column(db.Integer, db.ForeignKey('staff_membership.id'))
    __table_args__ = (db.CheckConstraint("delivery_status IN ('pending','sending','sent','disabled','configuration_required','failed','unknown','suppressed')", name='ck_staff_delivery_status'),
        db.ForeignKeyConstraint(['owner_id', 'role'], ['staff_role.owner_id', 'staff_role.key'], name='fk_staff_invite_owned_role'),
        db.CheckConstraint("state IN ('pending','accepted','revoked')", name='ck_invite_state'),
        db.Index('ix_staff_invite_seats', 'owner_id', 'state', 'expires_at'))


class StaffMembershipBusiness(db.Model):
    membership_id = db.Column(db.Integer, db.ForeignKey('staff_membership.id'), primary_key=True)
    business_id = db.Column(db.Integer, db.ForeignKey('business.id'), primary_key=True)


class StaffInvitationBusiness(db.Model):
    invitation_id = db.Column(db.Integer, db.ForeignKey('staff_invitation.id'), primary_key=True)
    business_id = db.Column(db.Integer, db.ForeignKey('business.id'), primary_key=True)


class StaffAuditEvent(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    audit_log_id = db.Column(db.Integer, db.ForeignKey('audit_log.id'), nullable=False, unique=True)
    owner_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    details = db.Column(db.JSON, nullable=False)


class AdminReportPreference(db.Model):
    user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='CASCADE'), primary_key=True)
    weekly_enabled = db.Column(db.Boolean, nullable=False, default=False)
    version = db.Column(db.Integer, nullable=False, default=1)
    auth_version = db.Column(db.Integer, nullable=False, default=0)
    mfa_verified = db.Column(db.Boolean, nullable=False, default=False)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class AdminReportDelivery(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='CASCADE'), nullable=False)
    week_start = db.Column(db.Date, nullable=False)
    recipient_digest = db.Column(db.String(64), nullable=False)
    status = db.Column(db.String(16), nullable=False, default='sending')
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    completed_at = db.Column(db.DateTime)
    __table_args__ = (
        db.UniqueConstraint('user_id', 'week_start', name='uq_admin_report_week'),
        db.CheckConstraint("status IN ('sending','sent','failed','unknown','suppressed')", name='ck_admin_report_delivery_status'),
    )


class AdminCustomerNote(db.Model):
    user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='CASCADE'), primary_key=True)
    body = db.Column(db.Text, nullable=False, default='')
    version = db.Column(db.Integer, nullable=False, default=1)
    updated_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class AdminCustomerMessage(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='CASCADE'), nullable=False)
    request_key = db.Column(db.String(64), nullable=False)
    content_digest = db.Column(db.String(64), nullable=False)
    status = db.Column(db.String(16), nullable=False, default='sending')
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    completed_at = db.Column(db.DateTime)
    __table_args__ = (
        db.UniqueConstraint('actor_id', 'request_key', name='uq_admin_message_request'),
        db.CheckConstraint("status IN ('sending','sent','failed','unknown')", name='ck_admin_message_status'),
    )


class AdminAlertPreference(db.Model):
    user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='CASCADE'), primary_key=True)
    failed_payments = db.Column(db.Boolean, nullable=False, default=False)
    security_alerts = db.Column(db.Boolean, nullable=False, default=False)
    daily_summary = db.Column(db.Boolean, nullable=False, default=False)
    version = db.Column(db.Integer, nullable=False, default=0)
    auth_version = db.Column(db.Integer, nullable=False, default=0)
    mfa_verified = db.Column(db.Boolean, nullable=False, default=False)


class AdminReminderSchedule(db.Model):
    key = db.Column(db.String(40), primary_key=True)
    enabled = db.Column(db.Boolean, nullable=False, default=False)
    actor_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    auth_version = db.Column(db.Integer, nullable=False)
    mfa_verified = db.Column(db.Boolean, nullable=False, default=False)
    version = db.Column(db.Integer, nullable=False, default=0)


class CustomerReminderPreference(db.Model):
    user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='CASCADE'), primary_key=True)
    stopped_at = db.Column(db.DateTime)
    last_contact_at = db.Column(db.DateTime)


class AdminReminderBatch(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    request_key = db.Column(db.String(100), nullable=False)
    content_digest = db.Column(db.String(64), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    __table_args__ = (db.UniqueConstraint('actor_id', 'request_key', name='uq_reminder_batch_request'),)


class AdminReminderDelivery(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    batch_id = db.Column(db.Integer, db.ForeignKey('admin_reminder_batch.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='CASCADE'), nullable=False, index=True)
    kind = db.Column(db.String(30), nullable=False)
    is_test = db.Column(db.Boolean, nullable=False, default=False)
    is_automatic = db.Column(db.Boolean, nullable=False, default=False)
    schedule_key = db.Column(db.String(40))
    recipient_digest = db.Column(db.String(64), nullable=False)
    body = db.Column(db.Text, nullable=False)
    email_status = db.Column(db.String(16), nullable=False, default='unused')
    override_reason = db.Column(db.String(300), nullable=False, default='')
    include_feedback = db.Column(db.Boolean, nullable=False, default=False)
    # Immutable eligibility period: a renewed/extended subscription is a new decision.
    period_end = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    completed_at = db.Column(db.DateTime)
    __table_args__ = (
        db.UniqueConstraint('batch_id', 'user_id', name='uq_reminder_batch_recipient'),
        db.CheckConstraint("email_status IN ('unused','sending','sent','failed','unknown','suppressed')", name='ck_reminder_email_status'),
    )


class AdminReminderFeedback(db.Model):
    delivery_id = db.Column(db.Integer, db.ForeignKey('admin_reminder_delivery.id', ondelete='CASCADE'), primary_key=True)
    reason = db.Column(db.String(30), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
",
            name='ck_staging_email_test_run_id_format',
        ).ddl_if(dialect='postgresql'),
        db.CheckConstraint(
            "expires_at = started_at + INTERVAL '1 hour'",
            name='ck_staging_email_test_run_one_hour_window',
        ).ddl_if(dialect='postgresql'),
        db.Index('ix_staging_email_test_runs_expiry', 'expires_at'),
    )


class EmailOutbox(db.Model):
    """Immutable inventory event snapshot; never contains transport credentials."""
    id = db.Column(db.Integer, primary_key=True)
    staging_test_run_id = db.Column(
        db.String(32),
        db.ForeignKey('staging_email_test_runs.run_id', ondelete='RESTRICT'),
        nullable=True,
    )
    staging_test_run = db.relationship(
        'StagingEmailTestRun', back_populates='outbox_records',
        foreign_keys=[staging_test_run_id],
    )
    business_id = db.Column(db.Integer, db.ForeignKey('business.id', ondelete='CASCADE'), nullable=False)
    recipient_user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='CASCADE'), nullable=False)
    recipient_email = db.Column(db.String(180), nullable=False)
    event_type = db.Column(db.String(40), nullable=False)
    event_key = db.Column(db.String(180), nullable=False, unique=True)
    subject = db.Column(db.String(240), nullable=False)
    template_name = db.Column(db.String(40), nullable=False, default='inventory_alert')
    payload = db.Column(db.JSON, nullable=False)
    status = db.Column(db.String(16), nullable=False, default='pending')
    attempt_count = db.Column(db.Integer, nullable=False, default=0)
    max_attempts = db.Column(db.Integer, nullable=False, default=5)
    next_attempt_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    last_attempt_at = db.Column(db.DateTime)
    claim_token = db.Column(db.String(32))
    claim_expires_at = db.Column(db.DateTime)
    sent_at = db.Column(db.DateTime)
    last_error = db.Column(db.String(80))
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    __table_args__ = (
        db.Index('ix_email_outbox_due', 'status', 'next_attempt_at', 'claim_expires_at'),
        db.Index('ix_email_outbox_staging_test_run', 'staging_test_run_id'),
        db.CheckConstraint("status IN ('pending','processing','sent','retry','failed','suppressed')", name='ck_email_outbox_status'),
        db.CheckConstraint('attempt_count >= 0 AND max_attempts > 0', name='ck_email_outbox_attempts'),
    )

class TransactionSubmission(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    business_id = db.Column(db.Integer, db.ForeignKey('business.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    operation = db.Column(db.String(32), nullable=False)
    key = db.Column(db.String(64), nullable=False)
    payload_hash = db.Column(db.String(64), nullable=False)
    result_reference = db.Column(db.String(120))
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    completed_at = db.Column(db.DateTime)
    __table_args__ = (db.UniqueConstraint('business_id', 'user_id', 'operation', 'key',
                                        name='uq_transaction_submission_scope'),)


class StaffRole(db.Model):
    owner_id = db.Column(db.Integer, db.ForeignKey('user.id'), primary_key=True)
    key = db.Column(db.String(32), primary_key=True)
    name = db.Column(db.String(80), nullable=False)
    permissions = db.Column(db.JSON, nullable=False)
    archived = db.Column(db.Boolean, nullable=False, default=False)


class StaffMembership(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    role = db.Column(db.String(32), nullable=False)
    duty_label = db.Column(db.String(100), nullable=False, default='')
    state = db.Column(db.String(16), nullable=False, default='active')
    grant_event_id = db.Column(db.Integer, nullable=False)
    grant_started_at = db.Column(db.DateTime, nullable=False)
    grant_pro_start = db.Column(db.DateTime, nullable=False)
    grant_subscription_id = db.Column(db.Integer, db.ForeignKey('recurring_subscription.id'), nullable=False)
    access_until = db.Column(db.DateTime, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    revoked_at = db.Column(db.DateTime)
    __table_args__ = (db.UniqueConstraint('owner_id', 'user_id', name='uq_staff_owner_user'),
        db.ForeignKeyConstraint(['owner_id', 'role'], ['staff_role.owner_id', 'staff_role.key'], name='fk_staff_member_owned_role'),
        db.CheckConstraint("state IN ('active','revoked')", name='ck_staff_state'),
        db.CheckConstraint('owner_id <> user_id', name='ck_staff_not_owner'))


class StaffInvitation(db.Model):
    delivery_status = db.Column(db.String(24), nullable=False, default='pending', server_default='pending')
    delivery_attempted_at = db.Column(db.DateTime)
    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    email = db.Column(db.String(180), nullable=False)
    role = db.Column(db.String(32), nullable=False)
    duty_label = db.Column(db.String(100), nullable=False, default='')
    token_digest = db.Column(db.String(64), nullable=False, unique=True)
    state = db.Column(db.String(16), nullable=False, default='pending')
    grant_event_id = db.Column(db.Integer, nullable=False)
    grant_started_at = db.Column(db.DateTime, nullable=False)
    grant_pro_start = db.Column(db.DateTime, nullable=False)
    grant_subscription_id = db.Column(db.Integer, db.ForeignKey('recurring_subscription.id'), nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    accepted_at = db.Column(db.DateTime)
    revoked_at = db.Column(db.DateTime)
    membership_id = db.Column(db.Integer, db.ForeignKey('staff_membership.id'))
    __table_args__ = (db.CheckConstraint("delivery_status IN ('pending','sending','sent','disabled','configuration_required','failed','unknown','suppressed')", name='ck_staff_delivery_status'),
        db.ForeignKeyConstraint(['owner_id', 'role'], ['staff_role.owner_id', 'staff_role.key'], name='fk_staff_invite_owned_role'),
        db.CheckConstraint("state IN ('pending','accepted','revoked')", name='ck_invite_state'),
        db.Index('ix_staff_invite_seats', 'owner_id', 'state', 'expires_at'))


class StaffMembershipBusiness(db.Model):
    membership_id = db.Column(db.Integer, db.ForeignKey('staff_membership.id'), primary_key=True)
    business_id = db.Column(db.Integer, db.ForeignKey('business.id'), primary_key=True)


class StaffInvitationBusiness(db.Model):
    invitation_id = db.Column(db.Integer, db.ForeignKey('staff_invitation.id'), primary_key=True)
    business_id = db.Column(db.Integer, db.ForeignKey('business.id'), primary_key=True)


class StaffAuditEvent(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    audit_log_id = db.Column(db.Integer, db.ForeignKey('audit_log.id'), nullable=False, unique=True)
    owner_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    details = db.Column(db.JSON, nullable=False)


class AdminReportPreference(db.Model):
    user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='CASCADE'), primary_key=True)
    weekly_enabled = db.Column(db.Boolean, nullable=False, default=False)
    version = db.Column(db.Integer, nullable=False, default=1)
    auth_version = db.Column(db.Integer, nullable=False, default=0)
    mfa_verified = db.Column(db.Boolean, nullable=False, default=False)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class AdminReportDelivery(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='CASCADE'), nullable=False)
    week_start = db.Column(db.Date, nullable=False)
    recipient_digest = db.Column(db.String(64), nullable=False)
    status = db.Column(db.String(16), nullable=False, default='sending')
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    completed_at = db.Column(db.DateTime)
    __table_args__ = (
        db.UniqueConstraint('user_id', 'week_start', name='uq_admin_report_week'),
        db.CheckConstraint("status IN ('sending','sent','failed','unknown','suppressed')", name='ck_admin_report_delivery_status'),
    )


class AdminCustomerNote(db.Model):
    user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='CASCADE'), primary_key=True)
    body = db.Column(db.Text, nullable=False, default='')
    version = db.Column(db.Integer, nullable=False, default=1)
    updated_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)


class AdminCustomerMessage(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='CASCADE'), nullable=False)
    request_key = db.Column(db.String(64), nullable=False)
    content_digest = db.Column(db.String(64), nullable=False)
    status = db.Column(db.String(16), nullable=False, default='sending')
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    completed_at = db.Column(db.DateTime)
    __table_args__ = (
        db.UniqueConstraint('actor_id', 'request_key', name='uq_admin_message_request'),
        db.CheckConstraint("status IN ('sending','sent','failed','unknown')", name='ck_admin_message_status'),
    )


class AdminAlertPreference(db.Model):
    user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='CASCADE'), primary_key=True)
    failed_payments = db.Column(db.Boolean, nullable=False, default=False)
    security_alerts = db.Column(db.Boolean, nullable=False, default=False)
    daily_summary = db.Column(db.Boolean, nullable=False, default=False)
    version = db.Column(db.Integer, nullable=False, default=0)
    auth_version = db.Column(db.Integer, nullable=False, default=0)
    mfa_verified = db.Column(db.Boolean, nullable=False, default=False)


class AdminReminderSchedule(db.Model):
    key = db.Column(db.String(40), primary_key=True)
    enabled = db.Column(db.Boolean, nullable=False, default=False)
    actor_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    auth_version = db.Column(db.Integer, nullable=False)
    mfa_verified = db.Column(db.Boolean, nullable=False, default=False)
    version = db.Column(db.Integer, nullable=False, default=0)


class CustomerReminderPreference(db.Model):
    user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='CASCADE'), primary_key=True)
    stopped_at = db.Column(db.DateTime)
    last_contact_at = db.Column(db.DateTime)


class AdminReminderBatch(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    actor_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    request_key = db.Column(db.String(100), nullable=False)
    content_digest = db.Column(db.String(64), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    __table_args__ = (db.UniqueConstraint('actor_id', 'request_key', name='uq_reminder_batch_request'),)


class AdminReminderDelivery(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    batch_id = db.Column(db.Integer, db.ForeignKey('admin_reminder_batch.id'), nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id', ondelete='CASCADE'), nullable=False, index=True)
    kind = db.Column(db.String(30), nullable=False)
    is_test = db.Column(db.Boolean, nullable=False, default=False)
    is_automatic = db.Column(db.Boolean, nullable=False, default=False)
    schedule_key = db.Column(db.String(40))
    recipient_digest = db.Column(db.String(64), nullable=False)
    body = db.Column(db.Text, nullable=False)
    email_status = db.Column(db.String(16), nullable=False, default='unused')
    override_reason = db.Column(db.String(300), nullable=False, default='')
    include_feedback = db.Column(db.Boolean, nullable=False, default=False)
    # Immutable eligibility period: a renewed/extended subscription is a new decision.
    period_end = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    completed_at = db.Column(db.DateTime)
    __table_args__ = (
        db.UniqueConstraint('batch_id', 'user_id', name='uq_reminder_batch_recipient'),
        db.CheckConstraint("email_status IN ('unused','sending','sent','failed','unknown','suppressed')", name='ck_reminder_email_status'),
    )


class AdminReminderFeedback(db.Model):
    delivery_id = db.Column(db.Integer, db.ForeignKey('admin_reminder_delivery.id', ondelete='CASCADE'), primary_key=True)
    reason = db.Column(db.String(30), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
