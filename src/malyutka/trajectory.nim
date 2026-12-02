## Trajectory export (todo/P2-trajectories.md): pure read-side export of saved
## sessions correlated with write-ahead journal outcomes, emitted as JSONL
## ("trajectory/1") for offline evaluation and training (M8 harness laboratory).
## Never executes anything; refuses to read a corrupt journal or overwrite a symlink.

import std/[algorithm, json, os, posix, strutils, tables]
import ./[types, session, journal, provider, compact]

var
  lO_NOFOLLOW {.importc: "O_NOFOLLOW", header: "<fcntl.h>".}: cint

const TrajectorySchema* = "trajectory/1"

proc actionToJson(a: ActionSummary): JsonNode =
  result = %*{
    "action": a.action,
    "tool": a.tool,
    "args": (if a.args.isNil: newJObject() else: a.args),
    "state": $a.state
  }
  if a.startedAt.len > 0: result["startedAt"] = %a.startedAt
  if a.reconciledAs.len > 0: result["reconciledAs"] = %a.reconciledAs

proc exportSession*(sess: LoadedSession; sessDir: string;
                    actions: seq[ActionSummary]; includeSystem = true): JsonNode =
  ## Builds one canonical trajectory/1 JSON object for `sess` and its correlated
  ## journal actions. Pure: performs no mutations.
  var msgs: seq[Message]
  var toolCalls = 0
  for m in sess.messages:
    if not includeSystem and m.role == rSystem: continue
    msgs.add m
    toolCalls += m.toolCalls.len
  var actArr = newJArray()
  var completed, failed, denied, unresolved = 0
  for a in actions:
    actArr.add actionToJson(a)
    case a.state
    of asCompleted: inc completed
    of asFailed: inc failed
    of asDenied: inc denied
    of asUnknownOutcome, asOwnerUnknown, asInProgress, asAckUnresolved: inc unresolved
    else: discard
  var lin = newJArray()
  for id in lineage(sessDir, sess.runId): lin.add %id
  %*{
    "schema": TrajectorySchema,
    "run": sess.runId,
    "parent": sess.meta.parent,
    "lineage": lin,
    "meta": {
      "title": sess.meta.title,
      "provider": sess.meta.provider,
      "model": sess.meta.model,
      "startedAt": sess.meta.startedAt,
      "updatedAt": sess.meta.updatedAt,
      "status": sess.meta.status
    },
    "messages": toWireMessages(msgs),
    "actions": actArr,
    "stats": {
      "messages": msgs.len,
      "toolCalls": toolCalls,
      "actions": actions.len,
      "completed": completed,
      "failed": failed,
      "denied": denied,
      "unresolved": unresolved,
      "estimatedTokens": estimateTokens(msgs)
    }
  }

proc exportTrajectories*(sessDir, jPath: string; spec = "all";
                         includeSystem = true): seq[JsonNode] =
  ## Reads session(s) and correlates them with journal records. Fails closed if
  ## the journal is corrupt. `spec` may be "all", "last", an exact run id, or a
  ## unique prefix.
  let scan = scanJournal(jPath)
  if scan.health == jhCorrupt:
    raise newException(JournalError, "cannot export trajectories: journal is corrupt (" &
      scan.problems.join("; ") & ")")
  var byRun = initTable[string, seq[ActionSummary]]()
  for a in scan.actions:
    if a.run.len > 0:
      byRun.mgetOrPut(a.run, @[]).add a
  var paths: seq[string]
  if spec == "all":
    var infos = listSessions(sessDir)
    # Chronological (oldest first) for dataset consumers.
    infos.reverse()
    for info in infos: paths.add info.path
  else:
    paths.add resolveSession(sessDir, spec)
  for p in paths:
    let s = loadSession(p)
    result.add exportSession(s, sessDir, byRun.getOrDefault(s.runId, @[]), includeSystem)

proc writeTrajectories*(path: string; records: seq[JsonNode]) =
  ## Atomically writes JSONL records (0600, O_NOFOLLOW temp + fsync + rename).
  ## Refuses if the target path is an existing symlink or directory.
  var st: Stat
  if lstat(cstring(path), st) == 0:
    if S_ISLNK(st.st_mode):
      raise newException(IOError, "refusing to overwrite symlink: " & path)
    if S_ISDIR(st.st_mode):
      raise newException(IOError, "target path is a directory: " & path)
  let dir = parentDir(path)
  if dir.len > 0: createDir(dir)
  let tmp = path & ".tmp-" & $getCurrentProcessId()
  discard posix.unlink(cstring(tmp))
  let fd = posix.open(cstring(tmp), O_WRONLY or O_CREAT or O_EXCL or O_CLOEXEC or lO_NOFOLLOW, 0o600)
  if fd < 0:
    raise newException(IOError, "cannot create export file " & tmp & ": " & $strerror(errno))
  var data = ""
  for r in records:
    data.add $r & "\n"
  var off = 0
  while off < data.len:
    let n = posix.write(fd, unsafeAddr data[off], data.len - off)
    if n < 0:
      if errno == EINTR: continue
      let e = $strerror(errno)
      discard posix.close(fd)
      discard posix.unlink(cstring(tmp))
      raise newException(IOError, "export write failed: " & e)
    off += n
  if fsync(fd) != 0:
    let e = $strerror(errno)
    discard posix.close(fd)
    discard posix.unlink(cstring(tmp))
    raise newException(IOError, "export fsync failed: " & e)
  discard posix.close(fd)
  moveFile(tmp, path)
