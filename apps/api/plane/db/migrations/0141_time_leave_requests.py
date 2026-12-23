# FORK: leave types, part-day hours and leave requests.
#
# Rows that exist today were recorded by a Super Admin and already lower expected hours, so they
# become ``approved`` / ``other``: ``status`` is added with the default ``approved`` (which fills
# every existing row) and only then changed to the model default, ``pending``.
#
# Reversing drops the status column, so a pending or rejected request would read as real leave.
# ``hide_unsupported_rows`` soft-deletes those rows (and hours rows) before the columns go.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models
from django.db.models import Value
from django.db.models.functions import Coalesce
from django.utils import timezone


def hide_unsupported_rows(apps, schema_editor):
    """Reverse only: hide the rows the old table cannot express."""
    MemberLeave = apps.get_model("db", "MemberLeave")
    hidden_at = Coalesce("deleted_at", Value(timezone.now()))
    # An hours row has to become a shape the old, narrower ``portion`` column can hold.
    MemberLeave._base_manager.filter(portion="hours").update(portion="full", minutes=None, deleted_at=hidden_at)
    MemberLeave._base_manager.exclude(status="approved").update(deleted_at=hidden_at)


class Migration(migrations.Migration):
    dependencies = [
        ("db", "0140_workspace_invite_settings"),
    ]

    operations = [
        migrations.AddField(
            model_name="memberleave",
            name="leave_type",
            field=models.CharField(
                choices=[("vacation", "Vacation"), ("sick", "Sick"), ("personal", "Personal"), ("other", "Other")],
                default="other",
                max_length=10,
            ),
        ),
        migrations.AddField(
            model_name="memberleave",
            name="minutes",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="memberleave",
            name="requested_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="time_leaves_requested",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="memberleave",
            name="review_note",
            field=models.CharField(blank=True, default="", max_length=500),
        ),
        migrations.AddField(
            model_name="memberleave",
            name="reviewed_at",
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="memberleave",
            name="reviewed_by",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="time_leaves_reviewed",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name="memberleave",
            name="status",
            field=models.CharField(
                choices=[
                    ("pending", "Pending"),
                    ("approved", "Approved"),
                    ("rejected", "Rejected"),
                    ("withdrawn", "Withdrawn"),
                ],
                default="approved",
                max_length=10,
            ),
        ),
        migrations.AlterField(
            model_name="memberleave",
            name="status",
            field=models.CharField(
                choices=[
                    ("pending", "Pending"),
                    ("approved", "Approved"),
                    ("rejected", "Rejected"),
                    ("withdrawn", "Withdrawn"),
                ],
                default="pending",
                max_length=10,
            ),
        ),
        migrations.AlterField(
            model_name="memberleave",
            name="portion",
            field=models.CharField(
                choices=[("full", "Full day"), ("half", "Half day"), ("hours", "Hours")], default="full", max_length=5
            ),
        ),
        migrations.AddConstraint(
            model_name="memberleave",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(
                        ("minutes__gt", 0),
                        ("minutes__isnull", False),
                        ("portion", "hours"),
                        ("start_date", models.F("end_date")),
                    ),
                    models.Q(models.Q(("portion", "hours"), _negated=True), ("minutes__isnull", True)),
                    _connector="OR",
                ),
                name="member_leave_hours_shape",
            ),
        ),
        # Last on purpose: when reversing it runs first, while the new columns still exist.
        migrations.RunPython(migrations.RunPython.noop, hide_unsupported_rows),
    ]
