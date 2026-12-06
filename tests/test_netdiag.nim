## Tests for the read-only host network troubleshooting tool (`net_diag`),
## strict argument validation, policy denial, loopback probes, and runAgent wiring.

import std/[asyncdispatch, json, os, posix, strutils, tables, unittest]
import malyutka/[types, provider, core, config, policy, tools, memory, netdiag, journal]

let root = getTempDir() / ("malyutka-netdiag-" & $getCurrentProcessId())
createDir(root)

suite "net_diag: capability, validation, and policy":
  test "net_diag exists only when allowNetdiag is true, with B0 in-process ceiling":
    var c = baseConfig()
    check "net_diag" notin toolsFor(c)
    c.allowNetdiag = true
    let reg = toolsFor(c)
    check "net_diag" in reg
    check reg["net_diag"].capability.realm == erInProcess
    check reg["net_diag"].capability.maxEffect == b0ReadOnly
    check reg["net_diag"].effectOf(%*{"action": "ping", "target": "1.1.1.1"}) == b0ReadOnly

  test "strict target, server, iface, and parameter validation":
    for good in ["127.0.0.1", "192.168.1.254", "1.1.1.1", "example.com", "sub-1.example.org", "::1", "2606:4700:4700::1111"]:
      check isValidTarget(good)
    for bad in ["", "-c", "--help", "1.1.1.1; rm -rf /", "a b", "http://1.1.1.1", "1.1.1.1/path",
                "169.254.169.254", "169.254.170.2", "169.254.1.1", "metadata.google.internal",
                "fd00:ec2::254", "user@host"]:
      check not isValidTarget(bad)

    check isValidServerIp("127.0.0.55") and isValidServerIp("1.1.1.1") and isValidServerIp("::1")
    check not isValidServerIp("dns.google")
    check not isValidServerIp("169.254.169.254")
    check not isValidServerIp("-x")

    check isValidIface("eno1") and isValidIface("wlan0") and isValidIface("br-01")
    check not isValidIface("../etc") and not isValidIface("eno1/sub") and not isValidIface("-a")

  test "policy layer denies invalid actions, injections, metadata endpoints, and bad ports":
    var c = baseConfig(); c.allowNetdiag = true
    let cap = toolsFor(c)["net_diag"].capability
    for okArgs in [
      %*{},
      %*{"action": "overview"},
      %*{"action": "interfaces"},
      %*{"action": "routes"},
      %*{"action": "neighbors"},
      %*{"action": "dns_config"},
      %*{"action": "link_stats", "iface": "lo"},
      %*{"action": "ping", "target": "127.0.0.1", "count": 1},
      %*{"action": "dns_lookup", "target": "example.com", "server": "1.1.1.1", "rrtype": "AAAA"},
      %*{"action": "traceroute", "target": "1.1.1.1", "max_hops": 5},
      %*{"action": "tcp_probe", "target": "127.0.0.1", "port": 80},
      %*{"action": "http_probe", "target": "1.1.1.1", "scheme": "https", "port": 443}
    ]:
      let d = compose(defaultLayers(), ToolCall(name: "net_diag", args: okArgs), cap, b0ReadOnly, c, "e")
      check d.verdict == vAllow

    for badArgs in [
      %*{"action": "iptables"},
      %*{"action": "ping"},
      %*{"action": "ping", "target": "-c 1 1.1.1.1"},
      %*{"action": "ping", "target": "1.1.1.1; id"},
      %*{"action": "ping", "target": "169.254.169.254"},
      %*{"action": "dns_lookup", "target": "example.com", "server": "not-an-ip"},
      %*{"action": "dns_lookup", "target": "example.com", "rrtype": "AXFR"},
      %*{"action": "link_stats", "iface": "../passwd"},
      %*{"action": "tcp_probe", "target": "127.0.0.1"},
      %*{"action": "tcp_probe", "target": "127.0.0.1", "port": 70000},
      %*{"action": "http_probe", "target": "127.0.0.1", "scheme": "file"},
      %*{"action": "http_probe", "target": "169.254.169.254"}
    ]:
      let d = compose(defaultLayers(), ToolCall(name: "net_diag", args: badArgs), cap, b0ReadOnly, c, "e")
      check d.verdict == vDeny
      check d.policyId == "netdiag.policy"

  test "config JSON loads allowNetdiag and system prompt only mentions it when enabled":
    let dir = root / "cfg"
    createDir(dir)
    writeFile(dir / "c.json", """{"allowNetdiag": true}""")
    let c = loadConfig(dir / "c.json", baseConfig())
    check c.allowNetdiag
    check "net_diag" notin buildSystemPrompt(baseConfig())
    check "net_diag" in buildSystemPrompt(c)

suite "net_diag: live host and loopback probes":
  test "interfaces, routes, dns_config, sockets, link_stats, and ping 127.0.0.1 work":
    var c = baseConfig(); c.allowNetdiag = true
    let tool = toolsFor(c)["net_diag"]

    let ri = tool.run(%*{"action": "interfaces"}, c)
    check ri.ok and "lo" in ri.output

    let rr = tool.run(%*{"action": "routes"}, c)
    check rr.ok and "ip route" in rr.output

    let rd = tool.run(%*{"action": "dns_config"}, c)
    check rd.ok and "/etc/resolv.conf" in rd.output

    let rl = tool.run(%*{"action": "link_stats", "iface": "lo"}, c)
    check rl.ok and "lo:" in rl.output and "rx_bytes=" in rl.output

    let rp = tool.run(%*{"action": "ping", "target": "127.0.0.1", "count": 1, "timeout_sec": 2}, c)
    check rp.ok and "127.0.0.1" in rp.output

  test "tcp_probe distinguishes listening vs closed loopback port":
    # Bind an ephemeral TCP listener on 127.0.0.1
    let srv = posix.socket(AF_INET, SOCK_STREAM, 0)
    check srv.cint >= 0
    defer: discard posix.close(srv.cint)
    var sa: Sockaddr_in
    zeroMem(addr sa, sizeof(sa))
    sa.sin_family = typeof(sa.sin_family)(AF_INET)
    sa.sin_addr.s_addr = htonl(INADDR_LOOPBACK)
    sa.sin_port = 0
    check posix.bindSocket(srv, cast[ptr SockAddr](addr sa), SockLen(sizeof(sa))) == 0
    check posix.listen(srv, 4) == 0
    var bound: Sockaddr_in
    var blen = SockLen(sizeof(bound))
    check posix.getsockname(srv, cast[ptr SockAddr](addr bound), addr blen) == 0
    let port = int(ntohs(bound.sin_port))

    let okRes = runTcpProbe("127.0.0.1", port, 2)
    check okRes.ok and "CONNECTED" in okRes.output

    discard posix.close(srv.cint)
    let failRes = runTcpProbe("127.0.0.1", port, 2)
    check not failRes.ok and "FAILED" in failRes.output

  test "end-to-end runAgent runs valid net_diag unasked (B0, unjournaled) and denies bad targets":
    let jpath = root / "state" / "netdiag.jsonl"
    removeFile(jpath)
    let j = openJournal(jpath)
    defer: j.close()
    var c = baseConfig(); c.allowNetdiag = true
    c.cwd = root / "ws"
    createDir(c.cwd)
    let p = newScriptedProvider(@[
      ModelAction(kind: makToolCalls, calls: @[
        ToolCall(id: "n1", name: "net_diag", args: %*{"action": "ping", "target": "127.0.0.1", "count": 1}),
        ToolCall(id: "n2", name: "net_diag", args: %*{"action": "ping", "target": "169.254.169.254"})]),
      ModelAction(kind: makFinal, text: "done")])
    let r = waitFor runAgent(p, "check network", c, journal = j)
    check r.halt == hrFinal
    check "127.0.0.1" in r.messages[3].content
    check r.messages[4].content.startsWith("DENIED by netdiag.policy")
    check getFileSize(j.path) == 0   # B0 read-only is never journaled

removeDir(root)
