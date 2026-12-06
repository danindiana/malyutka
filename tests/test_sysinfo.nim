## Tests for the read-only `sysinfo` tool, policy gate, config loading,
## and capability-gated system prompt guidance.

import std/[asyncdispatch, json, os, strutils, tables, unittest]
import malyutka/[types, provider, core, config, policy, tools, memory, sysinfo, journal]

let root = getTempDir() / ("malyutka-sysinfo-" & $getCurrentProcessId())
createDir(root)

proc freshWs(name: string): string =
  result = root / name
  removeDir(result)
  createDir(result)

suite "sysinfo: capability, policy, and formatting":
  test "sysinfo exists only when allowSysinfo is true, with B0 in-process ceiling":
    var c = baseConfig()
    check "sysinfo" notin toolsFor(c)
    c.allowSysinfo = true
    let reg = toolsFor(c)
    check "sysinfo" in reg
    check reg["sysinfo"].capability.realm == erInProcess
    check reg["sysinfo"].capability.maxEffect == b0ReadOnly
    check reg["sysinfo"].effectOf(%*{"topic": "inodes"}) == b0ReadOnly

  test "policy layer allows known topics and denies unknown or non-string topics":
    var c = baseConfig(); c.allowSysinfo = true
    let cap = toolsFor(c)["sysinfo"].capability
    for topic in SysinfoTopics:
      let d = compose(defaultLayers(), ToolCall(name: "sysinfo", args: %*{"topic": topic}),
                      cap, b0ReadOnly, c, "e1")
      check d.verdict == vAllow
    # Omitted topic defaults to summary -> ALLOW
    let dDef = compose(defaultLayers(), ToolCall(name: "sysinfo", args: %*{}),
                       cap, b0ReadOnly, c, "e2")
    check dDef.verdict == vAllow
    # Unknown topic -> DENY by sysinfo.topic (never reaches an approver)
    let dBad = compose(defaultLayers(), ToolCall(name: "sysinfo", args: %*{"topic": "secrets"}),
                       cap, b0ReadOnly, c, "e3")
    check dBad.verdict == vDeny
    check dBad.policyId == "sysinfo.topic"
    # Non-string topic -> DENY
    let dType = compose(defaultLayers(), ToolCall(name: "sysinfo", args: %*{"topic": 42}),
                        cap, b0ReadOnly, c, "e4")
    check dType.verdict == vDeny
    check dType.policyId == "sysinfo.topic"

  test "helper formatters and mount path unescaping":
    check unescapeMountPath("/mnt/my\\040drive\\011tab") == "/mnt/my drive\ttab"
    check fmtBytes(512'u64) == "512 B"
    check fmtBytes(2048'u64) == "2.0 KiB"
    check fmtCount(0'u64) == "0"
    check fmtCount(1234567'u64) == "1,234,567"

  test "config JSON loads allowSysinfo":
    let dir = freshWs("cfg")
    writeFile(dir / "cfg.json", """{"allowSysinfo": true}""")
    let c = loadConfig(dir / "cfg.json", baseConfig())
    check c.allowSysinfo

suite "sysinfo: live host and workspace inspection":
  test "os, cpu, memory, filesystems/inodes, and summary topics return real data":
    let ws = freshWs("live")
    writeFile(ws / "a.txt", "hello")
    var c = baseConfig()
    c.cwd = ws
    c.allowSysinfo = true
    let tool = toolsFor(c)["sysinfo"]

    let rOs = tool.run(%*{"topic": "os"}, c)
    check rOs.ok and "kernel:" in rOs.output

    let rCpu = tool.run(%*{"topic": "cpu"}, c)
    check rCpu.ok and "logical_cpus:" in rCpu.output

    let rMem = tool.run(%*{"topic": "memory"}, c)
    check rMem.ok and "ram_total:" in rMem.output

    let rFs = tool.run(%*{"topic": "filesystems"}, c)
    check rFs.ok and "inodes_used=" in rFs.output
    let rIn = tool.run(%*{"topic": "inodes"}, c)
    check rIn.ok and "inodes_used=" in rIn.output

    let rSum = tool.run(%*{}, c)
    check rSum.ok and "[os]" in rSum.output and "[filesystems]" in rSum.output and "[workspace]" in rSum.output
    check rSum.eventKind == "sysinfo.queried"
    check rSum.eventPayload["topic"].getStr == "summary"

  test "workspace topic counts workspace files and obeys I13 (skips .git and symlinks)":
    let ws = freshWs("ws-count")
    let outside = freshWs("outside")
    writeFile(outside / "secret.txt", "SECRET-DATA")
    createDir(ws / "sub")
    createDir(ws / ".git")
    writeFile(ws / "one.txt", "12345")
    writeFile(ws / "sub" / "two.txt", "1234567890")
    writeFile(ws / ".git" / "HEAD", "ref: refs/heads/main\n")
    createSymlink(outside / "secret.txt", ws / "link_file")
    createSymlink(outside, ws / "link_dir")
    var c = baseConfig()
    c.cwd = ws
    c.allowSysinfo = true
    let r = toolsFor(c)["sysinfo"].run(%*{"topic": "workspace"}, c)
    check r.ok
    check "regular_files: 2" in r.output
    check "directories: 1" in r.output
    check "15 B" in r.output
    check "SECRET-DATA" notin r.output

  test "end-to-end runAgent executes sysinfo unasked as B0 without journaling":
    let ws = freshWs("e2e")
    let jpath = root / "state" / "sysinfo.jsonl"
    removeFile(jpath)
    let j = openJournal(jpath)
    defer: j.close()
    var c = baseConfig()
    c.cwd = ws
    c.allowSysinfo = true
    let p = newScriptedProvider(@[
      ModelAction(kind: makToolCalls, calls: @[
        ToolCall(id: "s1", name: "sysinfo", args: %*{"topic": "inodes"}),
        ToolCall(id: "s2", name: "sysinfo", args: %*{"topic": "bad_topic"})]),
      ModelAction(kind: makFinal, text: "answered")])
    let r = waitFor runAgent(p, "count files on machine", c, journal = j)
    check r.halt == hrFinal
    check "inodes_used=" in r.messages[3].content
    check r.messages[4].content.startsWith("DENIED by sysinfo.topic")
    check getFileSize(j.path) == 0   # B0 is never journaled

suite "system prompt capability guidance":
  test "system prompt only mentions enabled capabilities":
    let bare = buildSystemPrompt(baseConfig())
    check bare == BaseSystemPrompt
    check "sysinfo" notin bare
    check "list_files" notin bare
    check "bubblewrap" notin bare

    var full = baseConfig()
    full.allowShell = true
    full.allowFiles = true
    full.allowSysinfo = true
    let sp = buildSystemPrompt(full)
    check sp.startsWith(BaseSystemPrompt)
    check "bubblewrap" in sp
    check "list_files" in sp
    check "sysinfo" in sp

    full.unconfinedHost = true
    let spHost = buildSystemPrompt(full)
    check "unconfined waiver active" in spHost
    check "bubblewrap" notin spHost

removeDir(root)
