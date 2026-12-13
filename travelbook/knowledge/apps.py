from django.apps import AppConfig


def tokens_before_any_photo() -> int:
    """What one call of L2 holds before any photo is in it: the estimated
    tokens of the system message and of the contract."""
    from travelbook.knowledge import l2

    return l2.estimate_tokens(l2.system_prompt()) + l2.estimate_tokens(
        l2.serialize(l2.build_context(language="ru", photos=[]))
    )


class KnowledgeConfig(AppConfig):
    """Knowledge: the results of L1 and L2, evidence, claims, memory, topics."""

    name = "travelbook.knowledge"
    label = "knowledge"

    def ready(self):
        # Say who answers for the references this module owns.
        from travelbook.catalog.lifecycle import register_evidence_owner
        from travelbook.catalog.reachability import register_readers
        from travelbook.knowledge import analysis, materialization, refs, services

        refs.register_resolvers()
        register_evidence_owner(services._materialization_evidence)
        register_readers(materialization.reachability_diagnostics, analysis.photo_reachability)

        # Say who runs the operations of L1. Both makers are called here, at
        # the worker's start: a blank model setting or id is refused now, and
        # the start ends with the error — never a per-job retry.
        from travelbook.jobs import registry
        from travelbook.knowledge import l1_job

        l1_job.register()
        registry.register_admission(l1_job.OPERATION, analysis.admission_scope)

        # Say who runs the grouping of L2 (the integration with PR-05): the
        # same start that registers L1 registers it, and a blank model setting
        # ends the start here too.
        from travelbook.knowledge import l2_job

        l2_job.register()

        # The handlers of the jobs of this module (``l1_job``, ``l2_job``)
        # are registered here, by the two calls above; the handler of the
        # plan is the interview's (``interview.apps``), registered at the
        # same start.

        self._check_the_budget_of_l2()

    def _check_the_budget_of_l2(self) -> None:
        """The budget of one call of L2 must hold the system message and the
        contract beside the reserve the answer keeps: a deployment whose
        budget minus its reserve cannot hold them would group no corpus,
        whatever its size, and is refused here, when Django starts in every
        process, rather than at the first job. What is refused here is what
        the plan refuses at run time, the one boundary and no other -- read
        as the plan reads it (``context_budget``: where the dated snapshot
        documents a smaller context than the setting, the documented one is
        what the start holds the reserve against too; W6)."""
        from django.core.exceptions import ImproperlyConfigured

        from travelbook.knowledge import l2

        try:
            budget = l2.context_budget()
            reserve = l2.output_reserve()
        except ValueError:
            # What is not a whole number is named by the validation of the
            # settings (``core.config``), which ran before this app was ready.
            return
        needed = tokens_before_any_photo()
        room = budget - reserve
        if room <= needed:
            raise ImproperlyConfigured(
                f"Invalid configuration:\n- the budget of one call of L2 in force "
                f"({l2.BUDGET_SETTING}, or the smaller context the snapshot documents) minus "
                f"{l2.OUTPUT_SETTING} leaves {room} estimated tokens, and the system message "
                f"and the contract of one call of L2 alone are {needed}: the photos of no trip "
                "could be grouped. Lower the reserve or raise the budget."
            )
