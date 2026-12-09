from django.apps import AppConfig


def tokens_before_any_photo() -> int:
    """What one call of L2 holds before any photo is in it: the estimated
    tokens of the system message and of the contract."""
    from travelbook.knowledge import l2

    return l2.estimate_tokens(l2.system_prompt()) + l2.estimate_tokens(
        l2.serialize(l2.build_context(language="ru", photos=[]))
    )


class KnowledgeConfig(AppConfig):
    """Knowledge: L1 and L2 results, evidence, claims, memory, topics."""

    name = "travelbook.knowledge"
    label = "knowledge"

    def ready(self):
        # Say who answers for the references this module owns.
        from travelbook.knowledge import refs

        refs.register_resolvers()

        # Say who runs the operations of L1. Both makers are called here, at
        # the worker's start: a blank model setting or id is refused now, and
        # the start ends with the error — never a per-job retry.
        from travelbook.knowledge import l1_job

        l1_job.register()

        # Say who runs the grouping of L2 (the integration with PR-05): the
        # same start that registers L1 registers it, and a blank model setting
        # ends the start here too.
        from travelbook.knowledge import l2_job

        l2_job.register()

        self._check_the_budget_of_l2()

    def _check_the_budget_of_l2(self) -> None:
        """The budget of one call of L2 must hold the system message and the
        contract beside the reserve the answer keeps: a deployment whose
        ``L2_INPUT_TOKENS - L2_OUTPUT_TOKENS`` cannot hold them would group no
        corpus, whatever its size, and is refused here, when Django starts in
        every process, rather than at the first job. What is refused here is
        what the plan refuses at run time, the one boundary and no other."""
        from django.conf import settings
        from django.core.exceptions import ImproperlyConfigured

        from travelbook.knowledge import l2

        budget = getattr(settings, l2.BUDGET_SETTING, None)
        reserve = getattr(settings, l2.OUTPUT_SETTING, None)
        # What is not a whole number is named by the validation of the
        # settings (``core.config``), which ran before this app was ready.
        if not (isinstance(budget, int) and not isinstance(budget, bool)):
            return
        if not (isinstance(reserve, int) and not isinstance(reserve, bool)):
            return
        needed = tokens_before_any_photo()
        room = budget - reserve
        if room <= needed:
            raise ImproperlyConfigured(
                f"Invalid configuration:\n- {l2.BUDGET_SETTING} minus {l2.OUTPUT_SETTING} "
                f"leaves {room} estimated tokens, and the system message and the contract "
                f"of one call of L2 alone are {needed}: the photos of no trip could be "
                "grouped. Lower the reserve or raise the budget."
            )
