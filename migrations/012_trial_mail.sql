-- The trial's own emails (dinkydash/trial_mail.py) share the notification
-- queue with the subscription notices: one row per family and email, which is
-- what sends each one at most once.

ALTER TABLE billing_notifications
    DROP CONSTRAINT billing_notifications_kind_check,
    ADD CONSTRAINT billing_notifications_kind_check CHECK (kind IN (
        'trial_setup', 'trial_check_in', 'trial_ending', 'trial_ended',
        'payment_failed', 'cancellation_scheduled', 'subscription_ended'));

-- Each trial email carries a link that stops the rest. `mail_token` is what
-- the link names: random, one per person, and good for nothing but that, so
-- the link needs no sign-in and a leaked one can only stop emails. Every
-- existing row gets its own value, because the default is evaluated per row.
-- `trial_mail_opt_out_at` is when they pressed it; NULL is still sending.
ALTER TABLE users
    ADD COLUMN mail_token UUID NOT NULL DEFAULT gen_random_uuid(),
    ADD COLUMN trial_mail_opt_out_at TIMESTAMPTZ;
CREATE UNIQUE INDEX users_mail_token ON users (mail_token);
