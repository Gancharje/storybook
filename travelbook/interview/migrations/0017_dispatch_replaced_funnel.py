"""Exact root replacement and stop generations (PR-14).

For a database coming from main (0012), generation zero is exact: stopping
and resuming are introduced by PR-14, and their evidence (stopped_at,
resumed_at, given_while_stopped) arrives in 0013 and 0014. Every earlier
answer belongs to a session that was never stopped. The new fields'
defaults therefore provide the entire backfill; no inference from times
or reassignment of earlier answers is needed.

Databases populated by PR-14 before this migration are not supported:
PR-14 was never on main. There is no backfill of replacements.

Reversing this migration discards branch plans and their branch-only rows
before 0016 restores the stricter branch constraint. Such rows, including
failed targeted plans without a departure, did not exist in 0012.
References to deleted branch rows are detached from surviving sessions
and later root prompts; existing root plans, stories and other 0012
records are not deleted. This is a rollback to the old schema, not a
reconstruction of the interview before PR-14 ran.
"""

import django.db.models.deletion
from django.db import migrations, models

# The normal written-once protections remain in force in the application.
# Suspend only these named triggers during the transactional removal of
# branch-only data, then restore them before leaving the migration.
ROLLBACK_BRANCHES = """
CREATE TEMP TABLE pr14_branch_plans ON COMMIT DROP AS
    SELECT id FROM interview_plan WHERE kind = 'branch';
CREATE TEMP TABLE pr14_branch_funnels ON COMMIT DROP AS
    SELECT id FROM interview_funnel
    WHERE plan_id IN (SELECT id FROM pr14_branch_plans);
CREATE TEMP TABLE pr14_branch_prompts ON COMMIT DROP AS
    SELECT id FROM interview_interaction
    WHERE funnel_id IN (SELECT id FROM pr14_branch_funnels);
CREATE TEMP TABLE pr14_branch_answers ON COMMIT DROP AS
    SELECT id FROM interview_answer
    WHERE interaction_id IN (SELECT id FROM pr14_branch_prompts);

ALTER TABLE interview_answer DISABLE TRIGGER answer_written_once;
ALTER TABLE interview_interaction DISABLE TRIGGER interaction_shown_once;
ALTER TABLE interview_questionvariant DISABLE TRIGGER variant_written_once;
ALTER TABLE interview_stage DISABLE TRIGGER stage_written_once;
ALTER TABLE interview_funnel DISABLE TRIGGER funnel_written_once;
ALTER TABLE interview_plan DISABLE TRIGGER plan_written_once;

-- Both dispatch and invite are PR-14 tables. Remove only those linked to
-- discarded branch rows here; 0013 removes the tables themselves.
DELETE FROM interview_invite
WHERE dispatch_id IN (
    SELECT id FROM interview_dispatch
    WHERE funnel_id IN (SELECT id FROM pr14_branch_funnels)
       OR replaced_funnel_id IN (SELECT id FROM pr14_branch_funnels)
);
UPDATE interview_invite SET answer_id = NULL, answered_at = NULL
WHERE answer_id IN (SELECT id FROM pr14_branch_answers);
DELETE FROM interview_dispatch
WHERE funnel_id IN (SELECT id FROM pr14_branch_funnels)
   OR replaced_funnel_id IN (SELECT id FROM pr14_branch_funnels);

-- Do not cascade the removal through a session or through an answer
-- that led to a later root prompt. These links cannot predate PR-14.
UPDATE interview_session SET funnel_id = NULL, stage = NULL, steps_reserved = 0
WHERE funnel_id IN (SELECT id FROM pr14_branch_funnels);
UPDATE interview_session SET plan_id = NULL
WHERE plan_id IN (SELECT id FROM pr14_branch_plans);
UPDATE interview_interaction SET after_id = NULL
WHERE after_id IN (SELECT id FROM pr14_branch_answers)
  AND id NOT IN (SELECT id FROM pr14_branch_prompts);

DELETE FROM interview_answer WHERE id IN (SELECT id FROM pr14_branch_answers);
DELETE FROM interview_interaction WHERE id IN (SELECT id FROM pr14_branch_prompts);
DELETE FROM interview_questionvariant
WHERE funnel_id IN (SELECT id FROM pr14_branch_funnels);
DELETE FROM interview_stage WHERE funnel_id IN (SELECT id FROM pr14_branch_funnels);
DELETE FROM interview_funnel WHERE id IN (SELECT id FROM pr14_branch_funnels);
DELETE FROM interview_plan WHERE id IN (SELECT id FROM pr14_branch_plans);

-- Drain deferred foreign-key checks before changing trigger state or
-- removing columns. The constraints themselves were never disabled.
SET CONSTRAINTS ALL IMMEDIATE;
ALTER TABLE interview_plan ENABLE TRIGGER plan_written_once;
ALTER TABLE interview_funnel ENABLE TRIGGER funnel_written_once;
ALTER TABLE interview_stage ENABLE TRIGGER stage_written_once;
ALTER TABLE interview_questionvariant ENABLE TRIGGER variant_written_once;
ALTER TABLE interview_interaction ENABLE TRIGGER interaction_shown_once;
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
        migrations.RunSQL(migrations.RunSQL.noop, ROLLBACK_BRANCHES),
    ]
