import std/[json, strutils, times]
import ./types

## Events are semantic; presentation is a view. Every event carries the run ID
## and a run-unique, monotonically increasing event ID (invariant 7).

type
  EventSink* = proc(kind: string; payload: JsonNode) {.closure.}
  Emitter* = ref object
    runId*: string
    counter*: int
    sink*: EventSink

proc newEmitter*(runId: string; sink: EventSink): Emitter =
  Emitter(runId: runId, counter: 0, sink: sink)

proc nextId*(e: Emitter): string =
  inc e.counter
  e.runId & "-" & align($e.counter, 4, '0')

proc emit*(e: Emitter; kind: string; payload: JsonNode; id = ""): string =
  ## Not {.discardable.}: implicit discards inside {.async.} procs trigger
  ## "internal error: yield in expr not lowered" on Nim 1.6.
  ## Emits with a fresh ID unless one was pre-allocated (e.g. a Decision's ID).
  result = if id.len > 0: id else: e.nextId()
  var p = if payload.isNil: newJObject() else: payload
  p["id"] = %result
  p["run"] = %e.runId
  e.sink(kind, p)

proc nowStamp(): string = now().format("yyyy-MM-dd'T'HH:mm:sszzz")

proc jsonlSink*(kind: string; payload: JsonNode) =
  var e = newJObject()
  e["ts"] = %nowStamp()
  e["kind"] = %kind
  e["payload"] = payload
  echo $e

proc nullSink*(kind: string; payload: JsonNode) = discard

proc ansi(code: int): string = "\e[" & $code & "m"

proc themeCode(t: Theme): int =
  case t
  of thWarsaw: 32 # phosphor green
  of thNato: 33   # amber
  of thPlain: 0

proc themed(t: Theme; s: string): string =
  if t == thPlain: return s
  ansi(themeCode(t)) & s & ansi(0)

proc banner*(theme: Theme; provider, model, shellMode: string) =
  let lines = [
    "+--------------------------------------------------------------+",
    "| MALYUTKA // 9M14                         GUIDANCE : READY    |",
    "| LINUX NATIVE AGENT HARNESS               LINK     : LOCAL    |",
    "+--------------------------------------------------------------+",
    "  PROVIDER  " & provider,
    "  MODEL     " & model,
    "  SHELL     " & shellMode,
    "  MODE      " & (if theme == thWarsaw: "WARSAW" elif theme == thNato: "NATO" else: "PLAIN"),
    "+--------------------------------------------------------------+"
  ]
  for line in lines: stderr.writeLine(themed(theme, line))

proc sanitizeTerminal*(s: string): string =
  ## Neutralises control characters and terminal escape sequences (C0, DEL, UTF-8 C1
  ## including CSI U+009B, and Unicode BiDi override/isolate controls) so untrusted
  ## model text cannot spoof approval prompts or console output.
  result = newStringOfCap(s.len)
  var i = 0
  while i < s.len:
    let b = ord(s[i])
    if b < 0x20 or b == 0x7F:
      result.add "\\x" & toHex(b, 2).toLowerAscii
      inc i
    elif b == 0xC2 and i + 1 < s.len and ord(s[i + 1]) in 0x80 .. 0x9F:
      result.add "\\u00" & toHex(ord(s[i + 1]), 2).toLowerAscii
      i += 2
    elif b == 0xE2 and i + 2 < s.len and (
        (ord(s[i + 1]) == 0x80 and ord(s[i + 2]) in {0x8E, 0x8F, 0xAA, 0xAB, 0xAC, 0xAD, 0xAE}) or
        (ord(s[i + 1]) == 0x81 and ord(s[i + 2]) in 0xA6 .. 0xA9)):
      let cp = ((b and 0x0F) shl 12) or ((ord(s[i + 1]) and 0x3F) shl 6) or (ord(s[i + 2]) and 0x3F)
      result.add "\\u" & toHex(cp, 4).toLowerAscii
      i += 3
    else:
      result.add s[i]
      inc i

proc short(s: string; n = 100): string =
  if s.len <= n: return s
  var cut = n
  while cut > 0 and (ord(s[cut]) and 0xC0) == 0x80: dec cut
  s[0 ..< cut] & "..."

proc consoleSink*(theme: Theme): EventSink =
  result = proc(kind: string; payload: JsonNode) =
    let id = payload{"id"}.getStr("")
    let seqPart = if id.len >= 4: id[^4 .. ^1] else: id
    var tag, detail: string
    case kind
    of "run.start":
      tag = "RUN "; detail = payload{"run"}.getStr & "  tools=" & $payload{"tools"}
    of "confinement.waived":
      tag = "WARN"; detail = "CONFINEMENT WAIVED: shell runs on host"
    of "step.start":
      tag = "STEP"; detail = "#" & $payload{"step"}.getInt
    of "tool.proposed":
      tag = "ACT "; detail = payload{"name"}.getStr & " " & short($payload{"args"})
    of "policy.decision":
      tag = "POL "; detail = "[" & payload{"verdict"}.getStr & "] " &
        payload{"effect"}.getStr & "  " & payload{"policy"}.getStr &
        (if payload{"reason"}.getStr.len > 0: ": " & payload{"reason"}.getStr else: "")
    of "tool.result":
      tag = "OBS "; detail = payload{"name"}.getStr & "  exit=" & $payload{"exitCode"}.getInt &
        (if payload{"truncated"}.getBool: " TRUNC" else: "") &
        (if payload{"timedOut"}.getBool: " TIMEOUT" else: "")
    of "journal.unknown_outcome":
      tag = "WARN"; detail = "UNKNOWN OUTCOME from run " & payload{"run"}.getStr & ": " &
        payload{"tool"}.getStr & " " & short($payload{"args"}, 60) & "  (malyutka journal)"
    of "journal.owner_unknown":
      tag = "WARN"; detail = "OWNER STATUS UNKNOWN for " & payload{"action"}.getStr & " (" &
        payload{"tool"}.getStr & "): cannot tell if its run is alive  (malyutka journal)"
    of "journal.degraded":
      tag = "WARN"; detail = "outcome not journaled: " & payload{"reason"}.getStr
    of "tool.cancelled":
      tag = "CNCL"; detail = payload{"name"}.getStr & "  " & payload{"reason"}.getStr
    of "confinement.failed":
      tag = "FAIL"; detail = payload{"reason"}.getStr
    of "approval.request":
      tag = "ASK "; detail = payload{"tool"}.getStr & " " & short($payload{"args"}, 60) &
        "  needs approval: " & payload{"reason"}.getStr
    of "approval.answer":
      tag = "APPR"; detail = payload{"answer"}.getStr & " (" & payload{"source"}.getStr & ")"
    of "session.saved":
      tag = "SAVE"; detail = payload{"status"}.getStr & " (" & $payload{"messages"}.getInt & " messages)"
    of "session.failed":
      tag = "WARN"; detail = "session not saved: " & payload{"reason"}.getStr
    of "memory.updated":
      tag = "MEM "; detail = payload{"op"}.getStr & " (" & $payload{"bytes"}.getInt & " bytes)"
    of "todo.update":
      tag = "TODO"; detail = $payload{"items"}.len & " item(s)"
    of "agent.final":
      tag = "DONE"; detail = short(payload{"text"}.getStr, 200)
    of "agent.halt":
      tag = "HALT"; detail = payload{"reason"}.getStr
    of "provider.retry":
      tag = "RTRY"; detail = "attempt " & $payload{"attempt"}.getInt & "/" &
        $payload{"maxRetries"}.getInt & " in " & $payload{"backoffMs"}.getInt & "ms: " &
        short(payload{"reason"}.getStr, 120)
    of "netrepair.called":
      tag = "NETR"; detail = payload{"verb"}.getStr & " (" & $payload{"bytes"}.getInt & " bytes" &
        (if payload{"refused"}.getBool: ", refused" else: "") & ")"
    of "netrepair.unavailable":
      tag = "WARN"; detail = "netrepair unavailable: " & payload{"reason"}.getStr
    of "sysinfo.queried":
      tag = "SYS "; detail = payload{"topic"}.getStr & " (" & $payload{"bytes"}.getInt & " bytes)"
    of "netdiag.called":
      let tgt = payload{"target"}.getStr
      tag = "NETD"; detail = payload{"action"}.getStr &
        (if tgt.len > 0: " " & tgt else: "") &
        " (" & $payload{"bytes"}.getInt & " bytes" &
        (if not payload{"ok"}.getBool(true): ", failed" else: "") & ")"
    else:
      tag = "EVT "; detail = kind & " " & short($payload)
    stderr.writeLine(themed(theme, "  " & seqPart & " " & tag & "  " & sanitizeTerminal(detail)))
