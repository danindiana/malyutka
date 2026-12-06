## General-purpose, read-only host network troubleshooting tool (`net_diag`).
##
## Gives models full layered visibility when connectivity fails (L1 link/carrier,
## L2 ARP/NDP neighbors, L3 interfaces/routes/ping/tracepath, L4 TCP reachability
## & listening sockets, DNS config & targeted resolver queries, HTTP/TLS HEAD
## timing probes, NetworkManager state, and recent network service logs) without
## weakening the bubblewrap shell sandbox, invoking a shell, or exposing secrets.
##
## Every external binary is executed directly via `runBounded` with an explicit
## argv array (never `/bin/sh -c`), scrubbed environment, clean fds, `/dev/null`
## stdin, bounded timeout, and bounded output.

import std/[algorithm, json, monotimes, os, posix, strutils, times]
import ./[types, sandbox]

var
  lO_NONBLOCK {.importc: "O_NONBLOCK", header: "<fcntl.h>".}: cint

const
  NetdiagActions* = [
    "overview",
    "interfaces",
    "routes",
    "neighbors",
    "dns_config",
    "nm_status",
    "link_stats",
    "sockets",
    "logs",
    "ping",
    "dns_lookup",
    "traceroute",
    "tcp_probe",
    "http_probe"
  ]
  NetdiagTargetActions* = [
    "ping",
    "dns_lookup",
    "traceroute",
    "tcp_probe",
    "http_probe"
  ]
  NetdiagRrTypes* = ["A", "AAAA", "CNAME", "MX", "NS", "TXT", "PTR", "SOA"]
  NetdiagSchemes* = ["https", "http"]
  BlockedMetadataHosts = [
    "169.254.169.254",
    "169.254.170.2",
    "fd00:ec2::254",
    "metadata.google.internal",
    "metadata.goog"
  ]
  MaxNetdiagBytes* = 48 * 1024
  DefaultProbeTimeoutSec = 10

proc isNetdiagAction*(a: string): bool =
  a in NetdiagActions

proc isValidTarget*(s: string): bool =
  ## Strict IPv4, IPv6, or RFC-style hostname (no URLs, no paths, no leading
  ## dash, no whitespace/metacharacters, no cloud metadata endpoints).
  if s.len == 0 or s.len > 253: return false
  if s[0] == '-' or s[0] == '.': return false
  let low = s.toLowerAscii
  if low in BlockedMetadataHosts or low.startsWith("169.254.") or low.startsWith("::ffff:169.254."):
    return false
  for ch in s:
    if ch notin {'a'..'z', 'A'..'Z', '0'..'9', '.', '-', ':'}:
      return false
  true

proc isValidServerIp*(s: string): bool =
  ## Strict IPv4 or IPv6 literal for DNS server override (no hostnames/flags).
  if s.len == 0 or s.len > 64: return false
  if s[0] == '-' or s[0] == '.': return false
  let low = s.toLowerAscii
  if low in BlockedMetadataHosts or low.startsWith("169.254.") or low.startsWith("::ffff:169.254."):
    return false
  var hasDot, hasColon = false
  for ch in s:
    if ch == '.': hasDot = true
    elif ch == ':': hasColon = true
    elif ch notin {'0'..'9', 'a'..'f', 'A'..'F'}: return false
  hasDot or hasColon

proc isValidIface*(s: string): bool =
  if s.len == 0 or s.len > 32: return false
  if s[0] in {'-', '.'} or ".." in s or '/' in s: return false
  for ch in s:
    if ch notin {'a'..'z', 'A'..'Z', '0'..'9', '_', '.', ':', '@', '-'}:
      return false
  true

proc optStr(args: JsonNode; key: string; default = ""): string =
  if args.kind == JObject and args.hasKey(key) and args[key].kind == JString:
    args[key].getStr.strip
  else: default

proc optInt(args: JsonNode; key: string; default: int): int =
  if args.kind == JObject and args.hasKey(key) and args[key].kind == JInt:
    args[key].getInt
  else: default

proc validateNetdiagArgs*(args: JsonNode): string =
  ## Pure argument validator shared by policy (`netdiag.policy`) and executor.
  ## Returns "" when valid, else the refusal reason.
  if args.kind != JObject:
    return "arguments must be a JSON object"
  if args.hasKey("action") and args["action"].kind != JString:
    return "action must be a string"
  let action = optStr(args, "action", "overview").toLowerAscii
  if not isNetdiagAction(action):
    return "unknown net_diag action '" & action & "' (allowed: " & NetdiagActions.join(", ") & ")"

  if action in NetdiagTargetActions:
    if not args.hasKey("target") or args["target"].kind != JString:
      return "action '" & action & "' requires a string target (hostname or IP)"
    let target = args["target"].getStr.strip
    if not isValidTarget(target):
      return "invalid or disallowed target: '" & target & "'"

  if args.hasKey("server"):
    if args["server"].kind != JString:
      return "server must be a string IP address"
    let srv = args["server"].getStr.strip
    if srv.len > 0 and not isValidServerIp(srv):
      return "invalid DNS server IP: '" & srv & "'"

  if args.hasKey("iface"):
    if args["iface"].kind != JString:
      return "iface must be a string"
    let iface = args["iface"].getStr.strip
    if iface.len > 0 and not isValidIface(iface):
      return "invalid interface name: '" & iface & "'"

  if args.hasKey("rrtype"):
    if args["rrtype"].kind != JString:
      return "rrtype must be a string"
    let rr = args["rrtype"].getStr.strip.toUpperAscii
    if rr.len > 0 and rr notin NetdiagRrTypes:
      return "unsupported DNS record type '" & rr & "' (allowed: " & NetdiagRrTypes.join(", ") & ")"

  if args.hasKey("scheme"):
    if args["scheme"].kind != JString:
      return "scheme must be a string"
    let sc = args["scheme"].getStr.strip.toLowerAscii
    if sc.len > 0 and sc notin NetdiagSchemes:
      return "unsupported scheme '" & sc & "' (allowed: https, http)"

  if action == "tcp_probe":
    if not args.hasKey("port") or args["port"].kind != JInt:
      return "tcp_probe requires an integer port (1-65535)"
    let p = args["port"].getInt
    if p < 1 or p > 65535:
      return "port out of range (1-65535): " & $p
  elif args.hasKey("port"):
    if args["port"].kind != JInt:
      return "port must be an integer (1-65535)"
    let p = args["port"].getInt
    if p < 1 or p > 65535:
      return "port out of range (1-65535): " & $p
  ""

proc readSmall(path: string; maxBytes = 16 * 1024): string =
  let fd = posix.open(cstring(path), O_RDONLY or O_CLOEXEC)
  if fd < 0: return ""
  defer: discard posix.close(fd)
  var buf: array[4096, char]
  while result.len < maxBytes:
    let n = posix.read(fd, addr buf[0], min(buf.len, maxBytes - result.len))
    if n < 0:
      if errno == EINTR: continue
      break
    if n == 0: break
    for i in 0 ..< n: result.add buf[i]

proc runCmd(binName: string; args: seq[string]; timeoutSec = DefaultProbeTimeoutSec;
            maxBytes = 16 * 1024): tuple[ok: bool, output: string, exitCode: int, timedOut: bool] =
  let exe = findExe(binName)
  if exe.len == 0:
    return (false, "[" & binName & " not installed]", 127, false)
  let r = runBounded(@[exe] & args, timeoutSec, maxBytes, "", -1, hostTree = true)
  var outp = r.output.strip(leading = false)
  if r.truncated: outp.add "\n[truncated]"
  if r.timedOut: outp.add "\n[timed out after " & $timeoutSec & "s]"
  (r.exitCode == 0 and not r.timedOut, outp, r.exitCode, r.timedOut)

proc section(title, body: string): string =
  "=== " & title & " ===\n" & (if body.strip.len > 0: body.strip(leading = false) else: "(empty)")

proc defaultGatewayV4(routeText: string): string =
  for line in routeText.splitLines:
    let toks = line.splitWhitespace
    if toks.len >= 3 and toks[0] == "default" and toks[1] == "via":
      if isValidTarget(toks[2]): return toks[2]
  ""

proc defaultIfaceV4(routeText: string): string =
  for line in routeText.splitLines:
    let toks = line.splitWhitespace
    if toks.len >= 5 and toks[0] == "default":
      let idx = toks.find("dev")
      if idx >= 0 and idx + 1 < toks.len and isValidIface(toks[idx + 1]):
        return toks[idx + 1]
  ""

proc readSysNetIface(iface: string): string =
  let base = "/sys/class/net/" & iface
  if not dirExists(base):
    return iface & ": interface not found in /sys/class/net"
  var lines: seq[string]
  var props: seq[string]
  for k in ["operstate", "carrier", "carrier_changes", "speed", "duplex", "mtu"]:
    let v = readSmall(base & "/" & k, 256).strip
    if v.len > 0: props.add k & "=" & v
  lines.add iface & ": " & (if props.len > 0: props.join("  ") else: "(no sysfs state)")
  var stats: seq[string]
  for k in ["rx_bytes", "tx_bytes", "rx_packets", "tx_packets",
            "rx_errors", "tx_errors", "rx_dropped", "tx_dropped"]:
    let v = readSmall(base & "/statistics/" & k, 256).strip
    if v.len > 0: stats.add k & "=" & v
  if stats.len > 0: lines.add "  stats: " & stats.join("  ")
  lines.join("\n")

proc collectLinkStats(iface: string): tuple[ok: bool, output: string] =
  if iface.len > 0:
    let txt = readSysNetIface(iface)
    return (not txt.endsWith("not found in /sys/class/net"), txt)
  var names: seq[string]
  try:
    for kind, path in walkDir("/sys/class/net"):
      let n = extractFilename(path)
      if n == "lo" or n.startsWith("veth"): continue
      if isValidIface(n): names.add n
  except OSError:
    return (false, "cannot list /sys/class/net")
  names.sort()
  if names.len == 0:
    return (true, "no non-loopback network interfaces found")
  var blocks: seq[string]
  for n in names:
    blocks.add readSysNetIface(n)
  (true, blocks.join("\n"))

proc collectDnsConfig(): string =
  var parts: seq[string]
  let rc = readSmall("/etc/resolv.conf", 8192)
  parts.add section("/etc/resolv.conf", rc)
  let nss = readSmall("/etc/nsswitch.conf", 8192)
  var hostLines: seq[string]
  for l in nss.splitLines:
    if l.strip.startsWith("hosts:"): hostLines.add l.strip
  if hostLines.len > 0:
    parts.add section("/etc/nsswitch.conf (hosts)", hostLines.join("\n"))
  let rs = runCmd("resolvectl", @["status"], timeoutSec = 5, maxBytes = 12 * 1024)
  if rs.exitCode != 127:
    parts.add section("resolvectl status", rs.output)
  parts.join("\n\n")

proc runDnsLookup(target, server, rrtype: string): tuple[ok: bool, output: string, exitCode: int] =
  let rr = if rrtype.len > 0: rrtype.toUpperAscii else: "A"
  if findExe("dig").len > 0:
    var args = @["+noall", "+answer", "+authority", "+comments", "+stats", "+time=3", "+tries=1"]
    if server.len > 0: args.add "@" & server
    args.add target
    args.add rr
    let r = runCmd("dig", args, timeoutSec = 8, maxBytes = 16 * 1024)
    return (r.ok, r.output, r.exitCode)
  if findExe("host").len > 0:
    var args = @["-W", "3", "-t", rr, target]
    if server.len > 0: args.add server
    let r = runCmd("host", args, timeoutSec = 8, maxBytes = 16 * 1024)
    return (r.ok, r.output, r.exitCode)
  if server.len > 0:
    return (false, "neither dig nor host is installed to query explicit server " & server, 127)
  let r = runCmd("getent", @["ahosts", target], timeoutSec = 5, maxBytes = 8192)
  (r.ok, r.output, r.exitCode)

proc runTraceroute(target: string; maxHops: int): tuple[ok: bool, output: string, exitCode: int, timedOut: bool] =
  let hops = min(20, max(1, maxHops))
  if findExe("tracepath").len > 0:
    return runCmd("tracepath", @["-n", "-m", $hops, target], timeoutSec = 20, maxBytes = 16 * 1024)
  if findExe("traceroute").len > 0:
    return runCmd("traceroute", @["-m", $hops, "-w", "2", target], timeoutSec = 20, maxBytes = 16 * 1024)
  (false, "neither tracepath nor traceroute is installed", 127, false)

proc addrToStr(ai: ptr AddrInfo): string =
  var buf: array[INET6_ADDRSTRLEN, char]
  if ai.ai_family == AF_INET:
    let sa = cast[ptr Sockaddr_in](ai.ai_addr)
    let p = inet_ntop(AF_INET, addr sa.sin_addr, cast[cstring](addr buf[0]), buf.len.int32)
    if p != nil: return $p
  elif ai.ai_family == AF_INET6:
    let sa = cast[ptr Sockaddr_in6](ai.ai_addr)
    let p = inet_ntop(AF_INET6, addr sa.sin6_addr, cast[cstring](addr buf[0]), buf.len.int32)
    if p != nil: return $p
  ""

proc runTcpProbe*(target: string; port, timeoutSec: int): tuple[ok: bool, output: string, exitCode: int, timedOut: bool] =
  ## Pure POSIX non-blocking TCP connect + immediate close. Sends zero bytes.
  let tSec = min(10, max(1, timeoutSec))
  var hints: AddrInfo
  zeroMem(addr hints, sizeof(hints))
  hints.ai_family = AF_UNSPEC
  hints.ai_socktype = SOCK_STREAM
  var res: ptr AddrInfo = nil
  let t0 = getMonoTime()
  let gai = getaddrinfo(cstring(target), cstring($port), addr hints, res)
  if gai != 0 or res == nil:
    return (false, "tcp_probe " & target & ":" & $port & " -> DNS/resolve failed: " & $gai_strerror(gai), 1, false)
  defer: freeaddrinfo(res)

  var attempts: seq[string]
  var cur = res
  var anyTimeout = false
  while cur != nil:
    let ipStr = addrToStr(cur)
    let fd = socket(cur.ai_family, cur.ai_socktype, cur.ai_protocol)
    if fd.cint < 0:
      attempts.add ipStr & ": socket error: " & $strerror(errno)
      cur = cur.ai_next
      continue
    discard fcntl(fd.cint, F_SETFD, FD_CLOEXEC)
    let fl = fcntl(fd.cint, F_GETFL)
    if fl >= 0: discard fcntl(fd.cint, F_SETFL, fl or lO_NONBLOCK)
    let cStart = getMonoTime()
    let rc = connect(fd, cur.ai_addr, cur.ai_addrlen)
    var connected = false
    var errMsg = ""
    if rc == 0:
      connected = true
    elif errno == EINPROGRESS:
      let deadline = cStart + initDuration(seconds = tSec)
      while true:
        let left = int((deadline - getMonoTime()).inMilliseconds)
        if left <= 0:
          anyTimeout = true
          errMsg = "timed out after " & $tSec & "s"
          break
        var pfd = TPollfd(fd: fd.cint, events: POLLOUT)
        let pr = poll(addr pfd, 1, cint(min(left, 250)))
        if pr < 0:
          if errno == EINTR: continue
          errMsg = "poll error: " & $strerror(errno)
          break
        if pr == 0: continue
        var soErr: cint = 0
        var soLen = SockLen(sizeof(soErr))
        if getsockopt(fd, SOL_SOCKET, SO_ERROR, addr soErr, addr soLen) != 0:
          errMsg = "getsockopt error: " & $strerror(errno)
        elif soErr == 0:
          connected = true
        else:
          errMsg = $strerror(soErr)
        break
    else:
      errMsg = $strerror(errno)
    discard posix.close(fd.cint)
    let ms = int((getMonoTime() - t0).inMilliseconds)
    if connected:
      return (true, "CONNECTED " & target & ":" & $port & " (ip=" & ipStr & ", " & $ms & "ms)", 0, false)
    attempts.add ipStr & ": " & errMsg
    cur = cur.ai_next
  (false, "FAILED " & target & ":" & $port & " (" & attempts.join("; ") & ")",
   (if anyTimeout: 124 else: 1), anyTimeout)

proc runHttpProbe(target, scheme: string; port, timeoutSec: int):
    tuple[ok: bool, output: string, exitCode: int, timedOut: bool] =
  let sc = if scheme.len > 0: scheme.toLowerAscii else: "https"
  let tSec = min(10, max(1, timeoutSec))
  let hostPart = if ':' in target: "[" & target & "]" else: target
  let portPart = if port > 0: ":" & $port else: ""
  let url = sc & "://" & hostPart & portPart & "/"
  let fmt = "url=" & url & " http_code=%{http_code} remote_ip=%{remote_ip} " &
            "dns_s=%{time_namelookup} connect_s=%{time_connect} " &
            "tls_s=%{time_appconnect} total_s=%{time_total}\n"
  runCmd("curl", @[
    "-sS", "-I",
    "--max-time", $tSec,
    "--connect-timeout", $min(tSec, 5),
    "--max-redirs", "0",
    "-o", "/dev/null",
    "-w", fmt,
    "--", url
  ], timeoutSec = tSec + 2, maxBytes = 8192)

proc collectOverview(): string =
  var parts: seq[string]
  let addrRes = runCmd("ip", @["-br", "addr"], timeoutSec = 5, maxBytes = 8192)
  parts.add section("interfaces (ip -br addr)", addrRes.output)

  let rt4 = runCmd("ip", @["route"], timeoutSec = 5, maxBytes = 8192)
  parts.add section("routes (ip route)", rt4.output)

  let rt6 = runCmd("ip", @["-6", "route", "show", "default"], timeoutSec = 5, maxBytes = 4096)
  if rt6.output.strip.len > 0:
    parts.add section("ipv6 default route", rt6.output)

  let neigh = runCmd("ip", @["neigh"], timeoutSec = 5, maxBytes = 8192)
  parts.add section("neighbors (ip neigh)", neigh.output)

  let nm = runCmd("nmcli", @["-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "dev"], timeoutSec = 5, maxBytes = 4096)
  if nm.exitCode != 127:
    parts.add section("NetworkManager devices", nm.output)

  let defIf = defaultIfaceV4(rt4.output)
  if defIf.len > 0:
    parts.add section("default interface link stats", readSysNetIface(defIf))

  let rc = readSmall("/etc/resolv.conf", 4096)
  parts.add section("/etc/resolv.conf", rc)

  # Quick layered reachability summary
  var checks: seq[string]
  let gw = defaultGatewayV4(rt4.output)
  if gw.len > 0:
    let pg = runCmd("ping", @["-n", "-c", "1", "-W", "2", "--", gw], timeoutSec = 4, maxBytes = 2048)
    checks.add "gateway (" & gw & "): " & (if pg.ok: "OK" else: "FAIL (exit=" & $pg.exitCode & ")")
  else:
    checks.add "gateway: NONE (no IPv4 default route)"

  let p1 = runCmd("ping", @["-n", "-c", "1", "-W", "2", "--", "1.1.1.1"], timeoutSec = 4, maxBytes = 2048)
  checks.add "internet_icmp (1.1.1.1): " & (if p1.ok: "OK" else: "FAIL (exit=" & $p1.exitCode & ")")

  let dnsSys = runDnsLookup("example.com", "", "A")
  checks.add "dns_system (example.com): " & (if dnsSys.ok and "ANSWER SECTION" in dnsSys.output: "OK"
    elif dnsSys.ok and dnsSys.output.strip.len > 0: "OK"
    else: "FAIL")

  let dnsExt = runDnsLookup("example.com", "1.1.1.1", "A")
  checks.add "dns_upstream (@1.1.1.1): " & (if dnsExt.ok and dnsExt.output.strip.len > 0: "OK" else: "FAIL")

  parts.add section("connectivity check", checks.join("\n"))
  parts.join("\n\n")

proc probeNetdiag*(): tuple[ok: bool, detail: string] =
  var found: seq[string]
  for b in ["ip", "ping", "dig", "tracepath", "ss", "nmcli", "resolvectl", "curl"]:
    if findExe(b).len > 0: found.add b
  if found.len == 0:
    return (false, "no standard networking utilities found (ip/ping/dig/ss)")
  (true, found.join(", "))

proc runNetDiag*(args: JsonNode; cfg: AgentConfig): ToolResult =
  let bad = validateNetdiagArgs(args)
  if bad.len > 0:
    return ToolResult(ok: false, output: "ERROR: " & bad, exitCode: 2)
  let action = optStr(args, "action", "overview").toLowerAscii
  let target = optStr(args, "target")
  let server = optStr(args, "server")
  let iface = optStr(args, "iface")
  let rrtype = optStr(args, "rrtype", "A")
  let scheme = optStr(args, "scheme", "https")
  let port = optInt(args, "port", 0)
  let maxOut = if cfg.maxOutputBytes > 0: min(cfg.maxOutputBytes, MaxNetdiagBytes) else: MaxNetdiagBytes

  var ok = true
  var output = ""
  var exitCode = 0
  var timedOut = false

  case action
  of "overview":
    output = collectOverview()
  of "interfaces":
    let a = runCmd("ip", @["-br", "addr"], timeoutSec = 5, maxBytes = 12 * 1024)
    let l = runCmd("ip", @["-s", "link"], timeoutSec = 5, maxBytes = 24 * 1024)
    ok = a.ok or l.ok
    exitCode = if ok: 0 else: a.exitCode
    output = section("ip -br addr", a.output) & "\n\n" & section("ip -s link", l.output)
  of "routes":
    let r4 = runCmd("ip", @["route"], timeoutSec = 5, maxBytes = 12 * 1024)
    let r6 = runCmd("ip", @["-6", "route"], timeoutSec = 5, maxBytes = 12 * 1024)
    let rl = runCmd("ip", @["rule"], timeoutSec = 5, maxBytes = 4096)
    ok = r4.ok or r6.ok
    exitCode = if ok: 0 else: r4.exitCode
    output = section("ip route", r4.output) & "\n\n" & section("ip -6 route", r6.output) &
             "\n\n" & section("ip rule", rl.output)
  of "neighbors":
    let r = runCmd("ip", @["neigh"], timeoutSec = 5, maxBytes = 16 * 1024)
    ok = r.ok; output = r.output; exitCode = r.exitCode; timedOut = r.timedOut
  of "dns_config":
    output = collectDnsConfig()
  of "nm_status":
    let g = runCmd("nmcli", @["general", "status"], timeoutSec = 5, maxBytes = 4096)
    let d = runCmd("nmcli", @["dev", "status"], timeoutSec = 5, maxBytes = 8192)
    let c = runCmd("nmcli", @["con", "show", "--active"], timeoutSec = 5, maxBytes = 8192)
    ok = g.ok or d.ok
    exitCode = if ok: 0 else: g.exitCode
    output = section("nmcli general status", g.output) & "\n\n" &
             section("nmcli dev status", d.output) & "\n\n" &
             section("nmcli con show --active", c.output)
  of "link_stats":
    let r = collectLinkStats(iface)
    ok = r.ok; output = r.output; exitCode = (if ok: 0 else: 1)
  of "sockets":
    let r = runCmd("ss", @["-tuln"], timeoutSec = 5, maxBytes = 24 * 1024)
    ok = r.ok; output = r.output; exitCode = r.exitCode; timedOut = r.timedOut
  of "logs":
    let lines = min(100, max(1, optInt(args, "lines", 40)))
    let r = runCmd("journalctl", @[
      "-u", "NetworkManager", "-u", "systemd-resolved",
      "--no-pager", "-n", $lines
    ], timeoutSec = 8, maxBytes = 24 * 1024)
    ok = r.ok; output = r.output; exitCode = r.exitCode; timedOut = r.timedOut
  of "ping":
    let count = min(5, max(1, optInt(args, "count", 3)))
    let waitSec = min(5, max(1, optInt(args, "timeout_sec", 2)))
    let r = runCmd("ping", @["-n", "-c", $count, "-W", $waitSec, "--", target],
                   timeoutSec = count * waitSec + 5, maxBytes = 12 * 1024)
    ok = r.ok; output = r.output; exitCode = r.exitCode; timedOut = r.timedOut
  of "dns_lookup":
    let r = runDnsLookup(target, server, rrtype)
    ok = r.ok; output = r.output; exitCode = r.exitCode
  of "traceroute":
    let maxHops = min(20, max(1, optInt(args, "max_hops", 15)))
    let r = runTraceroute(target, maxHops)
    ok = r.ok; output = r.output; exitCode = r.exitCode; timedOut = r.timedOut
  of "tcp_probe":
    let waitSec = min(10, max(1, optInt(args, "timeout_sec", 3)))
    let r = runTcpProbe(target, port, waitSec)
    ok = r.ok; output = r.output; exitCode = r.exitCode; timedOut = r.timedOut
  of "http_probe":
    let waitSec = min(10, max(1, optInt(args, "timeout_sec", 5)))
    let r = runHttpProbe(target, scheme, port, waitSec)
    ok = r.ok; output = r.output; exitCode = r.exitCode; timedOut = r.timedOut
  else:
    return ToolResult(ok: false, output: "ERROR: unknown action: " & action, exitCode: 2)

  var truncated = false
  if output.len > maxOut:
    output = output[0 ..< maxOut] & "\n[malyutka: net_diag output truncated at " & $maxOut & " bytes]"
    truncated = true

  ToolResult(
    ok: ok,
    output: output,
    exitCode: exitCode,
    truncated: truncated,
    timedOut: timedOut,
    eventKind: "netdiag.called",
    eventPayload: %*{"action": action, "target": target, "bytes": output.len,
                     "ok": ok, "truncated": truncated, "timedOut": timedOut}
  )
