## Frozen versioned interventions and delivery mechanics (SPEC-013, part 2).
##
## Holds no authority: produces an inert, harness-labelled user message at
## `step.start` (when zero tool calls are pending) and records delivery intent
## and result separately under the idempotency key `episode:k`. An intent
## without a result replays as AMBIGUOUS and is never silently retried.
##
## Frozen intervention texts for the RC-02 pilot:
##   - REDIRECT-v1: directional metacognitive nudge to pause, inspect evidence,
##     and reconsider the current trajectory before repeating work.
##   - PLACEBO-v1: neutral placebo with matched framing, delivery mechanics,
##     and character/token burden, carrying no directional steering.

import std/times
import ../types
import ./[randomizer, event_recorder, trial]

const
  RedirectV1Id* = "REDIRECT-v1"
  PlaceboV1Id* = "PLACEBO-v1"

  RedirectV1Text* =
    "Pause briefly before your next action. Review the tool outputs you have " &
    "already observed, check whether your current hypothesis matches the actual " &
    "evidence, and if recent steps have not narrowed the problem, switch to a " &
    "distinct, directly verifiable approach rather than repeating the same pattern."

  # Matched delivery mechanics and character/token burden (~290 chars vs ~294 chars),
  # carrying zero strategic or directional advice.
  PlaceboV1Text* =
    "Continue processing the active task using the tools and context already " &
    "available in this session. Your current workspace state, conversation " &
    "transcript, and configured capability boundaries remain unchanged while " &
    "this routine harness status checkpoint is recorded for the current step."

type
  InterventionSpec* = object
    id*: string
    text*: string
    isPlacebo*: bool

  DeliveryOutcome* = object
    attempted*: bool
    delivered*: bool
    idempotencyKey*: string
    interventionId*: string
    isPlacebo*: bool
    messageChars*: int
    detail*: string

proc idempotencyKey*(episode: string; k: int): string =
  episode & ":" & $k

proc interventionSpec*(id: string): InterventionSpec =
  case id
  of RedirectV1Id:
    InterventionSpec(id: RedirectV1Id, text: RedirectV1Text, isPlacebo: false)
  of PlaceboV1Id:
    InterventionSpec(id: PlaceboV1Id, text: PlaceboV1Text, isPlacebo: true)
  else:
    raise newException(ExperimentError, "unknown frozen intervention id: '" & id & "'")

proc knownIntervention*(id: string): bool =
  id == RedirectV1Id or id == PlaceboV1Id

proc formatInterventionMessage*(spec: InterventionSpec; episode: string; k: int): string =
  ## Harness-labelled message. Never pretends to be a system prompt or tool result.
  let tag = if spec.isPlacebo: "malyutka:harness-note" else: "malyutka:harness-note"
  "[" & tag & " id=" & spec.id & " key=" & idempotencyKey(episode, k) & "]\n" & spec.text

proc deliverIntervention*(t: Trial; messages: var seq[Message]; k: int;
                          arm: Arm; runId = ""; eventId = ""): DeliveryOutcome =
  ## Delivers a frozen intervention for an already-assigned decision point `k`.
  ##
  ## Write-ahead delivery protocol ("assignment is not delivery"):
  ##   1. Check trial active, arm eligible for delivery (REDIRECT, or CONTINUE
  ##      only when placebo mode is enabled), and idempotency key not yet attempted.
  ##   2. Durably record `delivery.intent` BEFORE touching `messages`. If that
  ##      write fails, disable the trial and deliver nothing.
  ##   3. Append the harness-labelled message to `messages` (strictly inert data).
  ##   4. Durably record `delivery` (delivered=true). If that write fails, the
  ##      trial disables itself and replay surfaces the point as AMBIGUOUS.
  result.idempotencyKey = idempotencyKey(t.episode, k)
  if t == nil or t.disabled:
    result.detail = "trial disabled"
    return
  if arm == armContinue and not t.placebo:
    result.detail = "continue arm without placebo"
    return
  let isPlacebo = (arm == armContinue)
  let specId = if isPlacebo: PlaceboV1Id else: t.design.intervention
  var spec: InterventionSpec
  try:
    spec = interventionSpec(specId)
  except ExperimentError as e:
    t.failure = e.msg
    result.detail = e.msg
    return

  result.interventionId = spec.id
  result.isPlacebo = isPlacebo

  # Idempotency guard: never silently retry an already-attempted (episode, k).
  if t.hasDeliveryAttempt(k):
    result.detail = "duplicate delivery suppressed for " & result.idempotencyKey
    return

  # Step 1: durable delivery.intent BEFORE modifying messages.
  if not t.recordDeliveryIntent(k, spec.id, isPlacebo, runId = runId, eventId = eventId):
    result.detail = "delivery intent not durable: " & t.failure
    return

  result.attempted = true
  let body = formatInterventionMessage(spec, t.episode, k)
  result.messageChars = body.len

  # Step 2: inject harness-labelled message at step.start (no pending tool calls).
  messages.add Message(role: rUser, content: body, createdAt: now())
  result.delivered = true
  result.detail = "injected"

  # Step 3: durable delivery result. If this fails, trial disables itself and
  # replay reports AMBIGUOUS (intent recorded without result).
  t.recordDeliveryResult(k, delivered = true, detail = result.detail,
                         isPlacebo = isPlacebo, messageChars = result.messageChars,
                         runId = runId, eventId = eventId)
