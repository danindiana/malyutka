## Host network repair helper client (netrepaird).
##
## Talks to a host-side root daemon over a Unix domain socket
## (/run/netrepair/netrepair.sock by default) using a fixed verb allowlist with
## no arguments. Read-only verbs (diag, help) are classified B0; mutating
## repair verbs are classified B3 and require operator approval via policy.
## When --allow-netrepair is enabled alongside the bwrap sandbox, ONLY the
## validated socket directory (/run/netrepair) is bind-mounted read-only into
## the sandbox; no NET_ADMIN, --share-net, or other /run entries are exposed.

import std/[json, monotimes, os, posix, strutils, times]
import ./types

const
  DefaultNetrepairSock* = "/run/netrepair/netrepair.sock"
  MaxNetrepairResponseBytes* = 64 * 1024
  DefaultNetrepairTimeoutSec* = 90
  NetrepairReadOnlyVerbs* = ["diag", "help"]
  NetrepairMutatingVerbs* = [
    "flush-dns",
    "restart-resolved",
    "dhcp-renew",
    "nm-reconnect",
    "restore-lan",
    "restart-networkmanager",
    "nic-bounce"
  ]
  NetrepairAllVerbs* = [
    "diag",
    "help",
    "flush-dns",
    "restart-resolved",
    "dhcp-renew",
    "nm-reconnect",
    "restore-lan",
    "restart-networkmanager",
    "nic-bounce"
  ]

var
  lO_NONBLOCK {.importc: "O_NONBLOCK", header: "<fcntl.h>".}: cint

proc resolveNetrepairSock*(cfgSock = ""): string =
  if cfgSock.len > 0: return cfgSock
  let env = getEnv("MALYUTKA_NETREPAIR_SOCK")
  if env.len > 0: env else: DefaultNetrepairSock

proc isNetrepairReadOnly*(verb: string): bool =
  verb in NetrepairReadOnlyVerbs

proc isNetrepairMutating*(verb: string): bool =
  verb in NetrepairMutatingVerbs

proc isNetrepairVerb*(verb: string): bool =
  verb in NetrepairAllVerbs

proc effectOfNetrepair*(args: JsonNode): EffectClass =
  let v = if args.kind == JObject and args.hasKey("verb") and
             args["verb"].kind == JString:
            args["verb"].getStr.strip
          else: ""
  if isNetrepairReadOnly(v): b0ReadOnly
  else: b3External

proc validateNetrepairSock*(sockPath: string): tuple[ok: bool, dir: string, detail: string] =
  ## Verifies sockPath is an absolute non-symlink Unix socket inside a real
  ## non-symlink directory, and that our uid/gid has read+write access.
  if sockPath.len == 0:
    return (false, "", "netrepair socket path is empty")
  if not sockPath.startsWith("/"):
    return (false, "", "netrepair socket path must be absolute: " & sockPath)
  var sun: Sockaddr_un
  if sockPath.len >= sizeof(sun.sun_path):
    return (false, "", "netrepair socket path exceeds sun_path limit: " & sockPath)
  for part in sockPath.split('/'):
    if part == "..":
      return (false, "", "netrepair socket path must not contain '..': " & sockPath)
  let dir = parentDir(sockPath)
  if dir.len == 0 or dir == "/":
    return (false, "", "netrepair socket must live in a dedicated directory, not '/'")
  var dst: Stat
  if lstat(cstring(dir), dst) != 0:
    return (false, "", "netrepair dir unavailable (" & dir & "): " & $strerror(errno))
  if not S_ISDIR(dst.st_mode):
    return (false, "", "netrepair dir is not a real directory (refusing symlink): " & dir)
  var sst: Stat
  if lstat(cstring(sockPath), sst) != 0:
    return (false, "", "netrepair socket unavailable (" & sockPath & "): " & $strerror(errno))
  if not S_ISSOCK(sst.st_mode):
    return (false, "", "netrepair path is not a Unix socket: " & sockPath)
  if posix.access(cstring(sockPath), R_OK or W_OK) != 0:
    return (false, "", "netrepair socket not accessible (" & sockPath & "): " & $strerror(errno))
  (true, dir, sockPath)

proc probeNetrepair*(sockPath = ""): tuple[ok: bool, detail: string] =
  let resolved = resolveNetrepairSock(sockPath)
  let v = validateNetrepairSock(resolved)
  (v.ok, v.detail)

proc netrepairSandboxDir*(cfg: AgentConfig): string =
  ## Returns the host directory to bind read-only into bwrap when
  ## --allow-netrepair is active and the socket validates; "" otherwise.
  if not cfg.allowNetrepair: return ""
  let v = validateNetrepairSock(resolveNetrepairSock(cfg.netrepairSock))
  if v.ok: v.dir else: ""

proc callNetrepairSock*(sockPath, verb: string;
                        timeoutSec = DefaultNetrepairTimeoutSec;
                        maxBytes = MaxNetrepairResponseBytes):
    tuple[ok: bool, output: string, truncated, timedOut: bool] =
  let v = verb.strip
  if not isNetrepairVerb(v):
    return (false, "ERROR: unknown netrepair verb '" & v & "' (allowed: " &
            NetrepairAllVerbs.join(", ") & ")", false, false)
  let check = validateNetrepairSock(sockPath)
  if not check.ok:
    return (false, "ERROR: " & check.detail, false, false)

  let fd = socket(AF_UNIX, SOCK_STREAM, 0)
  if fd.cint < 0:
    return (false, "ERROR: cannot create unix socket: " & $strerror(errno), false, false)
  defer: discard posix.close(fd.cint)
  discard fcntl(fd.cint, F_SETFD, FD_CLOEXEC)
  let flags = fcntl(fd.cint, F_GETFL)
  if flags >= 0:
    discard fcntl(fd.cint, F_SETFL, flags or lO_NONBLOCK)

  var sun: Sockaddr_un
  zeroMem(addr sun, sizeof(sun))
  sun.sun_family = typeof(sun.sun_family)(AF_UNIX)
  for i in 0 ..< sockPath.len:
    sun.sun_path[i] = sockPath[i]

  let deadline = getMonoTime() + initDuration(seconds = max(1, timeoutSec))
  proc msLeft(): int = int((deadline - getMonoTime()).inMilliseconds)

  let rc = connect(fd, cast[ptr SockAddr](addr sun), SockLen(sizeof(sun)))
  if rc != 0:
    if errno != EINPROGRESS:
      return (false, "ERROR: cannot connect to netrepaird (" & sockPath & "): " & $strerror(errno), false, false)
    while true:
      let left = msLeft()
      if left <= 0:
        return (false, "ERROR: timed out connecting to netrepaird after " & $timeoutSec & "s", false, true)
      var pfd = TPollfd(fd: fd.cint, events: POLLOUT)
      let pr = poll(addr pfd, 1, cint(min(left, 250)))
      if pr < 0:
        if errno == EINTR: continue
        return (false, "ERROR: poll failed while connecting: " & $strerror(errno), false, false)
      if pr == 0: continue
      var soErr: cint = 0
      var soLen = SockLen(sizeof(soErr))
      if getsockopt(fd, SOL_SOCKET, SO_ERROR, addr soErr, addr soLen) != 0:
        return (false, "ERROR: getsockopt failed: " & $strerror(errno), false, false)
      if soErr != 0:
        return (false, "ERROR: cannot connect to netrepaird (" & sockPath & "): " & $strerror(soErr), false, false)
      break

  # Send verb and half-close write side.
  var sent = 0
  while sent < v.len:
    let left = msLeft()
    if left <= 0:
      return (false, "ERROR: timed out writing to netrepaird after " & $timeoutSec & "s", false, true)
    var pfd = TPollfd(fd: fd.cint, events: POLLOUT)
    let pr = poll(addr pfd, 1, cint(min(left, 250)))
    if pr < 0:
      if errno == EINTR: continue
      return (false, "ERROR: poll failed while writing: " & $strerror(errno), false, false)
    if pr == 0: continue
    let n = posix.write(fd.cint, unsafeAddr v[sent], v.len - sent)
    if n < 0:
      if errno == EINTR or errno == EAGAIN or errno == EWOULDBLOCK: continue
      return (false, "ERROR: write to netrepaird failed: " & $strerror(errno), false, false)
    sent += n
  discard shutdown(fd, SHUT_WR)

  # Read bounded response until EOF or deadline.
  var buf = newStringOfCap(min(maxBytes, 8192))
  var chunk: array[4096, char]
  var truncated, timedOut = false
  while true:
    let left = msLeft()
    if left <= 0:
      timedOut = true
      break
    var pfd = TPollfd(fd: fd.cint, events: POLLIN)
    let pr = poll(addr pfd, 1, cint(min(left, 250)))
    if pr < 0:
      if errno == EINTR: continue
      break
    if pr == 0: continue
    let n = posix.read(fd.cint, addr chunk[0], chunk.len)
    if n < 0:
      if errno == EINTR or errno == EAGAIN or errno == EWOULDBLOCK: continue
      return (false, "ERROR: read from netrepaird failed: " & $strerror(errno), truncated, false)
    if n == 0: break
    let room = maxBytes - buf.len
    if room <= 0:
      truncated = true
      break
    elif n > room:
      for i in 0 ..< room: buf.add chunk[i]
      truncated = true
      break
    else:
      for i in 0 ..< n: buf.add chunk[i]

  if truncated:
    buf.add "\n[malyutka: netrepair output truncated at " & $maxBytes & " bytes]"
  if timedOut:
    buf.add "\n[malyutka: netrepair timed out after " & $timeoutSec & "s]"
  (not timedOut, buf, truncated, timedOut)

proc runNetRepair*(args: JsonNode; cfg: AgentConfig): ToolResult =
  if args.kind != JObject or not args.hasKey("verb") or args["verb"].kind != JString:
    return ToolResult(ok: false, output: "missing string argument: verb", exitCode: 2)
  let verb = args["verb"].getStr.strip
  if not isNetrepairVerb(verb):
    return ToolResult(ok: false,
      output: "unknown verb '" & verb & "'; allowed: " & NetrepairAllVerbs.join(", "),
      exitCode: 2)
  let sockPath = resolveNetrepairSock(cfg.netrepairSock)
  let timeoutSec = if cfg.netrepairTimeoutSec > 0: cfg.netrepairTimeoutSec else: DefaultNetrepairTimeoutSec
  let maxBytes = if cfg.maxOutputBytes > 0: min(cfg.maxOutputBytes, MaxNetrepairResponseBytes)
                 else: MaxNetrepairResponseBytes
  let r = callNetrepairSock(sockPath, verb, timeoutSec, maxBytes)
  let refused = r.output.startsWith("REFUSED:")
  ToolResult(
    ok: r.ok and not refused,
    output: r.output,
    exitCode: (if r.timedOut: 124 elif not r.ok or refused: 1 else: 0),
    truncated: r.truncated,
    timedOut: r.timedOut,
    eventKind: "netrepair.called",
    eventPayload: %*{"verb": verb, "bytes": r.output.len, "refused": refused,
                     "truncated": r.truncated, "timedOut": r.timedOut}
  )
