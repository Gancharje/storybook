"""Exact root replacement and stop generations (PR-14).

Historical sessions retain only their last stop and resume, not the count
or times of earlier stops. Backfill one generation where those timestamps,
the stopped state, or an answer's existing stopped mark attest to a stop.
Only answers demonstrably after the latest resume belong to the current
generation; uncertain answers and words of the last stop stay in the older
generation. This is a conservative eligibility stamp, not a reconstruction
of the full history. Existing timestamps, evidence and stopped marks stay
unchanged.

Databases populated by PR-14 before this migration are not supported:
PR-14 was never on main. Reverse removes the new fields; the earlier
migrations own their own data and schema when reversing to 0012.
"""

import django.db.models.deletion
from django.db import migrations, models


# The existing append-only trigger is suspended only for this transactional
# backfill of the newly added field, and restored before migration commit.
BACKFILL = """
UPDATE interview_session AS s
SET stop_generation = 1
WHERE s.stopped_at IS NOT NULL OR s.resumed_at IS NOT NULL OR s.status = 'stopped'
   OR EXISTS (
       SELECT 1 FROM interview_answer AS a
       WHERE a.session_id = s.id AND a.given_while_stopped
   );

ALTER TABLE interview_answer DISABLE TRIGGER answer_written_once;
UPDATE interview_answer AS a
SET stop_generation = 1
FROM interview_session AS s
WHERE a.session_id = s.id AND s.stop_generation = 1
  AND s.status <> 'stopped'
  AND s.resumed_at IS NOT NULL
  AND (s.stopped_at IS NULL OR s.resumed_at >= s.stopped_at)
  AND a.created_at > s.resumed_at
  AND NOT a.given_while_stopped;
ALTER TABLE interview_answer ENABLE TRIGGER answer_written_once;
"""


class Migration(migrations.Migration):
    dependencies = [
        ("interview", "0016_remove_plan_interview_plan_branch_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="dispatch",
            name="replaced_funnel",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="replacement_dispatches",
                to="interview.funnel",
            ),
        ),
        migrations.AddField(
            model_name="session",
            name="stop_generation",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.AddField(
            model_name="answer",
            name="stop_generation",
            field=models.PositiveIntegerField(default=0),
        ),
        migrations.RunSQL(BACKFILL, migrations.RunSQL.noop),
    ]
