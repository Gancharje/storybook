from django.apps import AppConfig


class InterviewConfig(AppConfig):
    """Interview: the L3 plan, sessions, step budget, interactions, L4 dispatch."""

    name = "travelbook.interview"
    label = "interview"

    def ready(self):
        from travelbook.gateway import runtime
        from travelbook.interview import l3, l3_job, l4, l4_job, refs
        from travelbook.jobs import registry
        from travelbook.jobs import services as job_services

        # Say who answers for the reference this module owns. The knowledge
        # module reaches an answer through the registry and never through here.
        refs.register_resolvers()
        # Say who runs the plan of L3 (the integration with PR-05 and PR-06):
        # the same start that registers L1 and L2 registers it, as
        # ``l2_job.register`` does for L2. Offline, the completer of the mode
        # is built here; live, the handler gets one resolved at the first
        # job, and the start itself asks nothing of the gateway. The model is
        # the one the settings name for L3: a blank ``RUNWARE_MODEL_L3`` ends
        # the start here -- never a per-job retry of a start-up mistake. The
        # runner's own checkpoint hands the answer of a paid call back to the
        # job before the plan is committed, as it does for L1 and L2.
        if runtime.mode() == "offline":
            completer = runtime.default_completer()
        else:
            from travelbook.knowledge.l1_job import _LazyCompleter

            completer = _LazyCompleter()
        l3_job.register(
            registry, completer, model_id=l3.configured_model(), checkpoint=job_services.checkpoint
        )
        # Say who runs the extraction of a boundary of L4, beside the plan:
        # the same start registers it, as it does for L3. The model is the
        # one the settings name for L4: a blank ``RUNWARE_MODEL_L4`` ends
        # the start here as a blank ``RUNWARE_MODEL_L3`` does. The runner's
        # own checkpoint hands the answer of a paid call back to the job
        # before the extraction is committed, as the plan's registration
        # does. The contract with the other part fixes the checkpoint
        # parameter of ``l4_job.register``: until the two parts are merged
        # that parameter is not in this copy's handler, and the start of
        # the extraction fails there -- nothing is registered, and the
        # tests of the start stay red, waiting for J1.
        try:
            l4_job.register(
                registry,
                completer,
                model_id=l4.configured_model(),
                checkpoint=job_services.checkpoint,
            )
        except TypeError as missing:
            if "checkpoint" not in str(missing):
                raise
            return
