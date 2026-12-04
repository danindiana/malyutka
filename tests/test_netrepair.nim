## Host network repair (netrepaird) unit, policy, socket, and sandbox tests.

import std/[asyncdispatch, json, os, osproc, posix, strutils, tables, unittest]
import malyutka/[types, config, sandbox, policy, tools, netrepair, core, provider, events, approval, journal]

let testTmp = getTempDir() / ("malyutka-netrepair-t-" & $getCurrentProcessId())
createDir(testTmp)

proc startFakeNetrepaird(sockPath: string; mode = "normal"): Process =
  let script = """
import os, socket, sys, time
sock_path, mode = sys.argv[1], sys.argv[2]
if os.path.exists(sock_path):
    os.unlink(sock_path)
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.bind(sock_path)
os.chmod(sock_path, 0o600)
s.listen(8)
s.settimeout(15)
try:
    for _ in range(12):
        try:
            c, _ = s.accept()
        except socket.timeout:
            break
        c.settimeout(5)
        verb = c.recv(128).decode(errors="replace").strip()
        if mode == "slow":
            time.sleep(3)
            c.sendall(b"LATE\n")
        elif mode == "big":
            c.sendall(b"X" * 8192)
        elif verb == "diag":
            c.sendall(b"HEALTH gateway=ok internet(1.1.1.1)=ok dns=ok\n")
        elif verb == "help":
            c.sendall(b"verbs: diag help flush-dns\n")
        elif verb == "flush-dns":
            c.sendall(b"ACTION flush-dns\n--- after ---\nHEALTH gateway=ok\n")
        elif verb == "nic-bounce":
            c.sendall(b"REFUSED: gateway, internet and DNS all work right now.\n")
        else:
            c.sendall(f"unknown verb {verb!r}\n".encode())
        c.close()
finally:
    s.close()
    if os.path.exists(sock_path):
        os.unlink(sock_path)
"""
  result = startProcess("/usr/bin/python3", args = ["-I", "-c", script, sockPath, mode], options = {})
  for _ in 0 ..< 40:
    if fileExists(sockPath) or symlinkExists(sockPath):
      var st: Stat
      if lstat(cstring(sockPath), st) == 0 and S_ISSOCK(st.st_mode):
        break
    sleep(50)

suite "netrepair: verbs, effects, and policy":
  test "verb allowlist and effect classification":
    check isNetrepairVerb("diag")
    check isNetrepairVerb("help")
    check isNetrepairReadOnly("diag")
    check isNetrepairReadOnly("help")
    check not isNetrepairMutating("diag")
    for v in ["flush-dns", "restart-resolved", "dhcp-renew", "nm-reconnect",
              "restore-lan", "restart-networkmanager", "nic-bounce"]:
      check isNetrepairVerb(v)
      check isNetrepairMutating(v)
      check not isNetrepairReadOnly(v)
      check effectOfNetrepair(%*{"verb": v}) == b3External
    check effectOfNetrepair(%*{"verb": "diag"}) == b0ReadOnly
    check effectOfNetrepair(%*{"verb": "help"}) == b0ReadOnly
    for bad in ["", "ufw disable", "diag --verbose", "diag\nflush-dns", "reboot"]:
      check not isNetrepairVerb(bad)

  test "policy kernel: diag/help ALLOW, mutating ASK, unknown DENY":
    let cap = Capability(name: "net_repair", realm: erInProcess, maxEffect: b3External)
    let cfg = baseConfig()
    let layers = defaultLayers()

    let dDiag = compose(layers, ToolCall(id: "c1", name: "net_repair", args: %*{"verb": "diag"}),
                        cap, b0ReadOnly, cfg, "E1")
    check dDiag.verdict == vAllow

    let dMut = compose(layers, ToolCall(id: "c2", name: "net_repair", args: %*{"verb": "flush-dns"}),
                       cap, b3External, cfg, "E2")
    check dMut.verdict == vAsk
    check dMut.policyId == "netrepair.ask"

    let dBad = compose(layers, ToolCall(id: "c3", name: "net_repair", args: %*{"verb": "ufw disable"}),
                       cap, b3External, cfg, "E3")
    check dBad.verdict == vDeny
    check dBad.policyId == "netrepair.ask"

suite "netrepair: socket validation and sandbox argv":
  test "rejects relative, traversal, missing, regular file, and symlink paths":
    check not validateNetrepairSock("").ok
    check not validateNetrepairSock("relative/netrepair.sock").ok
    check not validateNetrepairSock("/tmp/../run/netrepair.sock").ok
    check not validateNetrepairSock("/netrepair.sock").ok
    check not validateNetrepairSock(testTmp / "does-not-exist.sock").ok

    let regDir = testTmp / "regdir"
    createDir(regDir)
    let regFile = regDir / "not-a-sock"
    writeFile(regFile, "hello")
    check not validateNetrepairSock(regFile).ok

    let symDir = testTmp / "symdir"
    removeFile(symDir)
    createSymlink(regDir, symDir)
    check not validateNetrepairSock(symDir / "not-a-sock").ok
    removeFile(symDir)

  test "bwrapArgv omits netrepair by default and binds read-only when opted in":
    let plain = bwrapArgv("/tmp/ws", "true")
    check "--ro-bind" in plain
    check not ("/run/netrepair" in plain)
    check "--unshare-all" in plain
    check not ("--share-net" in plain)

    let nrDir = testTmp / "nr-mount-dir"
    createDir(nrDir)
    let withNr = bwrapArgv("/tmp/ws", "true", netrepairDir = nrDir)
    var found = false
    for i in 0 ..< withNr.len - 2:
      if withNr[i] == "--ro-bind" and withNr[i + 1] == nrDir and withNr[i + 2] == nrDir:
        found = true
        check i > withNr.find("--tmpfs")
        check i > withNr.find("--bind-fd")
    check found
    check "--unshare-all" in withNr
    check not ("--share-net" in withNr)

    # Symlink directory is refused by bwrapArgv too
    let symNr = testTmp / "nr-sym-dir"
    removeFile(symNr)
    createSymlink(nrDir, symNr)
    let withSym = bwrapArgv("/tmp/ws", "true", netrepairDir = symNr)
    check not (symNr in withSym)
    removeFile(symNr)

  test "config JSON loads allowNetrepair, netrepairSock, and netrepairTimeoutSec":
    let cfgPath = testTmp / "cfg.json"
    writeFile(cfgPath, """{"allowNetrepair": true, "netrepairSock": "/run/netrepair/netrepair.sock", "netrepairTimeoutSec": 45}""")
    let c = loadConfig(cfgPath, baseConfig())
    check c.allowNetrepair
    check c.netrepairSock == "/run/netrepair/netrepair.sock"
    check c.netrepairTimeoutSec == 45

    let badCfg = testTmp / "bad.json"
    writeFile(badCfg, """{"netrepairTimeoutSec": 0}""")
    expect ValueError:
      discard loadConfig(badCfg, baseConfig())

suite "netrepair: fake netrepaird end-to-end":
  test "diag runs unasked, mutating verb asks/denies or approves, refusal flagged":
    let sockDir = testTmp / "sockdir"
    createDir(sockDir)
    let sockPath = sockDir / "netrepair.sock"
    let srv = startFakeNetrepaird(sockPath, "normal")
    defer:
      srv.terminate(); discard srv.waitForExit(); srv.close()
      removeFile(sockPath)

    check validateNetrepairSock(sockPath).ok
    check validateNetrepairSock(sockPath).dir == sockDir

    # Symlink pointing to the valid socket must be rejected.
    let symSock = sockDir / "link.sock"
    removeFile(symSock)
    createSymlink(sockPath, symSock)
    check not validateNetrepairSock(symSock).ok
    removeFile(symSock)

    var cfg = baseConfig()
    cfg.allowNetrepair = true
    cfg.netrepairSock = sockPath
    check netrepairSandboxDir(cfg) == sockDir

    let reg = toolsFor(cfg)
    check reg.hasKey("net_repair")

    # Direct tool calls
    let rDiag = reg["net_repair"].run(%*{"verb": "diag"}, cfg)
    check rDiag.ok
    check rDiag.exitCode == 0
    check "HEALTH gateway=ok" in rDiag.output
    check rDiag.eventKind == "netrepair.called"

    let rRefused = reg["net_repair"].run(%*{"verb": "nic-bounce"}, cfg)
    check not rRefused.ok
    check rRefused.exitCode == 1
    check "REFUSED:" in rRefused.output
    check rRefused.eventPayload{"refused"}.getBool

    # Through guidance loop: diag succeeds with deny-all approver; flush-dns asks and is denied
    let jDir = testTmp / "jstate"
    createDir(jDir)
    let j = openJournal(jDir / "journal.jsonl", writer = "test-netrepair")
    defer: j.close()

    let pDeny = newScriptedProvider(@[
      ModelAction(kind: makToolCalls, calls: @[
        ToolCall(id: "c1", name: "net_repair", args: %*{"verb": "diag"}),
        ToolCall(id: "c2", name: "net_repair", args: %*{"verb": "flush-dns"})
      ]),
      ModelAction(kind: makFinal, text: "done")
    ])
    var verdicts: seq[tuple[verdict, policy, reason: string]]
    let sink: EventSink = proc(kind: string; payload: JsonNode) =
      if kind == "policy.decision":
        verdicts.add (payload{"verdict"}.getStr, payload{"policy"}.getStr, payload{"reason"}.getStr)
    let res1 = waitFor runAgent(pDeny, "check net", cfg, registry = reg, sink = sink,
                                journal = j, approver = denyApprover())
    check res1.halt == hrFinal
    check verdicts.len == 2
    check verdicts[0].verdict == "ALLOW"
    check verdicts[1].verdict == "DENY"
    check verdicts[1].policy == "approval.user"
    check "netrepair.ask" in verdicts[1].reason
    var sawDiag, sawDenied = false
    for m in res1.messages:
      if m.role == rTool and "HEALTH gateway=ok" in m.content: sawDiag = true
      if m.role == rTool and "DENIED" in m.content: sawDenied = true
    check sawDiag
    check sawDenied

    # Through guidance loop with approving approver: flush-dns executes and is journaled
    let pAllow = newScriptedProvider(@[
      ModelAction(kind: makToolCalls, calls: @[
        ToolCall(id: "c3", name: "net_repair", args: %*{"verb": "flush-dns"})
      ]),
      ModelAction(kind: makFinal, text: "repaired")
    ])
    let alwaysOk: Approver = proc(req: ApprovalRequest; em: Emitter): ApprovalReply =
      ApprovalReply(answer: aaOnce, source: "test")
    let res2 = waitFor runAgent(pAllow, "repair dns", cfg, registry = reg, sink = nullSink,
                                journal = j, approver = alwaysOk)
    check res2.halt == hrFinal
    var sawAction = false
    for m in res2.messages:
      if m.role == rTool and "ACTION flush-dns" in m.content: sawAction = true
    check sawAction

    # Optional live bwrap test (runs when bwrap is available on host / CI)
    let (bwOk, _) = probeBwrap()
    if bwOk:
      let ws = testTmp / "nr-ws"
      createDir(ws)
      var sc = baseConfig()
      sc.cwd = ws
      sc.allowShell = true
      sc.allowNetrepair = true
      sc.netrepairSock = sockPath
      sc.shellTimeoutSec = 5
      let shReg = toolsFor(sc)
      let pyCmd = "python3 -I -c \"import socket;s=socket.socket(socket.AF_UNIX);s.connect('" &
        sockPath & "');s.sendall(b'diag');s.shutdown(socket.SHUT_WR);print(s.recv(256).decode())\""
      let rIn = shReg["shell"].run(%*{"command": pyCmd}, sc)
      check rIn.exitCode == 0
      check "HEALTH gateway=ok" in rIn.output

      # Without allowNetrepair, sandbox cannot reach the socket
      sc.allowNetrepair = false
      let shRegOff = toolsFor(sc)
      let rOut = shRegOff["shell"].run(%*{"command": pyCmd & " 2>&1; true"}, sc)
      check "HEALTH gateway=ok" notin rOut.output

  test "output cap truncation and socket timeout":
    let bigDir = testTmp / "bigdir"
    createDir(bigDir)
    let bigSock = bigDir / "netrepair.sock"
    let srvBig = startFakeNetrepaird(bigSock, "big")
    defer:
      srvBig.terminate(); discard srvBig.waitForExit(); srvBig.close()
      removeFile(bigSock)
    let rb = callNetrepairSock(bigSock, "diag", timeoutSec = 5, maxBytes = 256)
    check rb.ok
    check rb.truncated
    check "truncated" in rb.output

    let slowDir = testTmp / "slowdir"
    createDir(slowDir)
    let slowSock = slowDir / "netrepair.sock"
    let srvSlow = startFakeNetrepaird(slowSock, "slow")
    defer:
      srvSlow.terminate(); discard srvSlow.waitForExit(); srvSlow.close()
      removeFile(slowSock)
    let rs = callNetrepairSock(slowSock, "diag", timeoutSec = 1, maxBytes = 4096)
    check not rs.ok
    check rs.timedOut
    check "timed out" in rs.output

removeDir(testTmp)
