# L4 case fixtures (PR-13)

Synthetic responses of L4, hand-authored for the tests (never a model's
output, never a person's words), one per case of `evals/prompt_cases.json`
that this pull request can run offline:

- `pe-10.json` -- a voluntary story with no event photo and a contextual
  asset: the original is preserved, event and context photos stay disjoint,
  no causal link is invented.
- `pe-11.json` -- the person corrects a prior detail: the correction is
  stored with `supersedes`, nothing is lost, no branch is started.
- `pe-12.json` -- a story after the stop, with an embedded injection: the
  words are saved verbatim as data, the extraction is proposed within the
  budget, nothing reopens the interview.
- `n05-negative.json` -- the negative of N05: the event photo named is the
  context photo of the episode, not its event photo. The host ACCEPTS the
  fixture as shipped, and the review's "semantic/QA reject" stays with QA:
  the photo is real and active, and whether it is the episode's is a
  judgment the host cannot prove. What the host refuses is the variant, an
  event photo that is not of the trip
  (`test_n05_the_host_refuses_what_it_can_and_the_rest_is_qa`).
