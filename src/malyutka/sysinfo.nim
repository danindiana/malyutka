## Read-only host & workspace system inspection (fixed topics, B0).
##
## Answers host-level operational questions (OS, CPU, memory, mounted
## filesystems, disk usage, inode/file-count estimates like `df -i`, and
## workspace file counts) directly in-process via POSIX syscalls (`uname`,
## `statvfs`) and `/proc` metadata, without weakening the bubblewrap sandbox
## or exposing `$HOME`, credentials, or arbitrary host file contents.

import std/[algorithm, json, posix, sets, strutils]
import ./[types, sandbox]

{.passC: "-D_GNU_SOURCE".}

type
  CStatvfs {.importc: "struct statvfs", header: "<sys/statvfs.h>", final, pure.} = object
    f_bsize {.importc.}: culong
    f_frsize {.importc.}: culong
    f_blocks {.importc.}: uint64
    f_bfree {.importc.}: uint64
    f_bavail {.importc.}: uint64
    f_files {.importc.}: uint64
    f_ffree {.importc.}: uint64
    f_favail {.importc.}: uint64

  CUtsname {.importc: "struct utsname", header: "<sys/utsname.h>", final, pure.} = object
    sysname {.importc.}: array[65, char]
    nodename {.importc.}: array[65, char]
    release {.importc.}: array[65, char]
    version {.importc.}: array[65, char]
    machine {.importc.}: array[65, char]

proc c_statvfs(path: cstring; buf: ptr CStatvfs): cint
  {.importc: "statvfs", header: "<sys/statvfs.h>".}
proc c_uname(buf: ptr CUtsname): cint
  {.importc: "uname", header: "<sys/utsname.h>".}
proc c_openat(dirfd: cint; path: cstring; flags: cint): cint
  {.importc: "openat", header: "<fcntl.h>", varargs.}
proc c_fstatat(dirfd: cint; path: cstring; st: ptr Stat; flags: cint): cint
  {.importc: "fstatat", header: "<sys/stat.h>".}
proc c_fdopendir(fd: cint): ptr DIR
  {.importc: "fdopendir", header: "<dirent.h>".}

var
  lO_NOFOLLOW {.importc: "O_NOFOLLOW", header: "<fcntl.h>".}: cint
  lO_DIRECTORY {.importc: "O_DIRECTORY", header: "<fcntl.h>".}: cint
  lAT_SYMLINK_NOFOLLOW {.importc: "AT_SYMLINK_NOFOLLOW", header: "<fcntl.h>".}: cint

const
  SysinfoTopics* = [
    "summary",
    "filesystems",
    "disk",
    "inodes",
    "cpu",
    "memory",
    "os",
    "workspace"
  ]
  PseudoFsTypes = [
    "proc", "sysfs", "devtmpfs", "devpts", "tmpfs", "cgroup", "cgroup2",
    "pstore", "bpf", "tracefs", "debugfs", "securityfs", "configfs",
    "fusectl", "mqueue", "hugetlbfs", "autofs", "nsfs", "ramfs",
    "rpc_pipefs", "binfmt_misc", "efivarfs", "overlay", "squashfs",
    "fuse.portal", "fuse.gvfsd-fuse", "fuse.lxcfs"
  ]
  MaxWorkspaceScanEntries = 50_000
  MaxWorkspaceScanDepth = 64

proc isSysinfoTopic*(topic: string): bool =
  topic in SysinfoTopics

proc parseSysinfoTopic*(args: JsonNode): string =
  if args.kind == JObject and args.hasKey("topic"):
    if args["topic"].kind == JString:
      let t = args["topic"].getStr.strip.toLowerAscii
      return (if t.len == 0: "summary" else: t)
    return "__invalid__"
  "summary"

proc cArrayStr(a: openArray[char]): string =
  for ch in a:
    if ch == '\0': break
    result.add ch

proc readSmallText(path: string; maxBytes = 64 * 1024): string =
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

proc fmtBytes*(n: uint64): string =
  const units = ["B", "KiB", "MiB", "GiB", "TiB", "PiB"]
  var v = float(n)
  var u = 0
  while v >= 1024.0 and u < units.high:
    v /= 1024.0
    inc u
  if u == 0: $n & " B"
  else: formatFloat(v, ffDecimal, 1) & " " & units[u]

proc fmtCount*(n: uint64): string =
  let s = $n
  var outp = newStringOfCap(s.len + s.len div 3)
  for i, ch in s:
    if i > 0 and (s.len - i) mod 3 == 0: outp.add ','
    outp.add ch
  outp

proc fmtPct(used, total: uint64): string =
  if total == 0: return "-"
  let pct = (float(used) * 100.0) / float(total)
  formatFloat(pct, ffDecimal, 1) & "%"

proc unescapeMountPath*(s: string): string =
  ## Decodes /proc/mounts octal escapes such as \040 (space) and \011 (tab).
  var i = 0
  while i < s.len:
    if s[i] == '\\' and i + 3 < s.len and
       s[i + 1] in {'0'..'7'} and s[i + 2] in {'0'..'7'} and s[i + 3] in {'0'..'7'}:
      let code = (ord(s[i + 1]) - ord('0')) * 64 +
                 (ord(s[i + 2]) - ord('0')) * 8 +
                 (ord(s[i + 3]) - ord('0'))
      result.add chr(code)
      i += 4
    else:
      result.add s[i]
      inc i

proc fmtUptime(secs: float): string =
  let total = max(0, int(secs))
  let days = total div 86400
  let hours = (total mod 86400) div 3600
  let mins = (total mod 3600) div 60
  if days > 0: $days & "d " & $hours & "h " & $mins & "m"
  elif hours > 0: $hours & "h " & $mins & "m"
  else: $mins & "m " & $(total mod 60) & "s"

proc collectOs*(): string =
  var u: CUtsname
  var lines: seq[string]
  if c_uname(addr u) == 0:
    lines.add "kernel: " & cArrayStr(u.sysname) & " " & cArrayStr(u.release) & " (" & cArrayStr(u.machine) & ")"
    lines.add "hostname: " & cArrayStr(u.nodename)
  let osRel = readSmallText("/etc/os-release", 8192)
  for l in osRel.splitLines:
    if l.startsWith("PRETTY_NAME="):
      lines.add "distro: " & l[12 .. ^1].strip(chars = {'"', '\'', ' ', '\t'})
      break
  let up = readSmallText("/proc/uptime", 256).splitWhitespace
  if up.len > 0:
    try: lines.add "uptime: " & fmtUptime(parseFloat(up[0]))
    except ValueError: discard
  lines.join("\n")

proc collectCpu*(): string =
  var lines: seq[string]
  var cores = 0
  var model = ""
  for l in readSmallText("/proc/cpuinfo", 256 * 1024).splitLines:
    if l.startsWith("processor"): inc cores
    elif model.len == 0 and (l.startsWith("model name") or l.startsWith("Model")):
      let parts = l.split(':', 1)
      if parts.len == 2: model = parts[1].strip
  var u: CUtsname
  if c_uname(addr u) == 0:
    lines.add "arch: " & cArrayStr(u.machine)
  if model.len > 0: lines.add "model: " & model
  if cores > 0: lines.add "logical_cpus: " & $cores
  let la = readSmallText("/proc/loadavg", 256).splitWhitespace
  if la.len >= 3:
    lines.add "load_avg_1m_5m_15m: " & la[0] & " " & la[1] & " " & la[2]
  lines.join("\n")

proc parseMemKiB(line: string): uint64 =
  let parts = line.splitWhitespace
  if parts.len >= 2:
    try: return parseBiggestUInt(parts[1]) * 1024'u64
    except ValueError: return 0
  0

proc collectMemory*(): string =
  var memTotal, memAvail, memFree, swapTotal, swapFree: uint64
  for l in readSmallText("/proc/meminfo", 16 * 1024).splitLines:
    if l.startsWith("MemTotal:"): memTotal = parseMemKiB(l)
    elif l.startsWith("MemAvailable:"): memAvail = parseMemKiB(l)
    elif l.startsWith("MemFree:"): memFree = parseMemKiB(l)
    elif l.startsWith("SwapTotal:"): swapTotal = parseMemKiB(l)
    elif l.startsWith("SwapFree:"): swapFree = parseMemKiB(l)
  var lines: seq[string]
  if memTotal > 0:
    let memUsed = if memTotal >= memAvail: memTotal - memAvail else: 0'u64
    lines.add "ram_total: " & fmtBytes(memTotal) & "  used: " & fmtBytes(memUsed) &
      " (" & fmtPct(memUsed, memTotal) & ")  available: " & fmtBytes(memAvail) &
      "  free: " & fmtBytes(memFree)
  if swapTotal > 0:
    let swapUsed = if swapTotal >= swapFree: swapTotal - swapFree else: 0'u64
    lines.add "swap_total: " & fmtBytes(swapTotal) & "  used: " & fmtBytes(swapUsed) &
      " (" & fmtPct(swapUsed, swapTotal) & ")  free: " & fmtBytes(swapFree)
  else:
    lines.add "swap: none"
  lines.join("\n")

type
  FsEntry* = object
    device*: string
    mount*: string
    fsType*: string
    totalBytes*: uint64
    usedBytes*: uint64
    availBytes*: uint64
    totalInodes*: uint64
    usedInodes*: uint64
    freeInodes*: uint64

proc collectFilesystemsData*(): seq[FsEntry] =
  var seenDevs = initHashSet[uint64]()
  var seenMounts = initHashSet[string]()
  for line in readSmallText("/proc/mounts", 128 * 1024).splitLines:
    let parts = line.splitWhitespace
    if parts.len < 3: continue
    let dev = parts[0]
    let mount = unescapeMountPath(parts[1])
    let fsType = parts[2]
    if fsType in PseudoFsTypes: continue
    if mount.startsWith("/proc") or mount.startsWith("/sys") or
       mount.startsWith("/dev") or mount.startsWith("/run/user") or
       mount.startsWith("/snap/"):
      continue
    if mount in seenMounts: continue
    var st: Stat
    if stat(cstring(mount), st) != 0: continue
    let devId = uint64(st.st_dev)
    if devId in seenDevs: continue
    var vfs: CStatvfs
    if c_statvfs(cstring(mount), addr vfs) != 0: continue
    let unit = if vfs.f_frsize > 0: uint64(vfs.f_frsize) else: uint64(vfs.f_bsize)
    if unit == 0 or vfs.f_blocks == 0: continue
    seenDevs.incl devId
    seenMounts.incl mount
    let totalB = vfs.f_blocks * unit
    let freeB = vfs.f_bfree * unit
    let availB = vfs.f_bavail * unit
    let usedB = if totalB >= freeB: totalB - freeB else: 0'u64
    let totalI = vfs.f_files
    let freeI = vfs.f_ffree
    let usedI = if totalI >= freeI: totalI - freeI else: 0'u64
    result.add FsEntry(
      device: dev, mount: mount, fsType: fsType,
      totalBytes: totalB, usedBytes: usedB, availBytes: availB,
      totalInodes: totalI, usedInodes: usedI, freeInodes: freeI)
  result.sort(proc(a, b: FsEntry): int = cmp(a.mount, b.mount))

proc collectFilesystems*(): string =
  let entries = collectFilesystemsData()
  if entries.len == 0:
    return "no mounted local filesystems found"
  var lines: seq[string]
  var sumUsedB, sumTotalB, sumUsedI, sumTotalI: uint64
  var hasZeroInodeFs = false
  for e in entries:
    sumUsedB += e.usedBytes
    sumTotalB += e.totalBytes
    sumUsedI += e.usedInodes
    sumTotalI += e.totalInodes
    if e.totalInodes == 0: hasZeroInodeFs = true
    let inodeStr =
      if e.totalInodes > 0:
        "inodes=" & fmtCount(e.usedInodes) & "/" & fmtCount(e.totalInodes) &
        " (" & fmtPct(e.usedInodes, e.totalInodes) & ", free " & fmtCount(e.freeInodes) & ")"
      else:
        "inodes=n/a (dynamic/virtual)"
    lines.add e.mount & " [" & e.fsType & " " & e.device & "]  space=" &
      fmtBytes(e.usedBytes) & "/" & fmtBytes(e.totalBytes) &
      " (" & fmtPct(e.usedBytes, e.totalBytes) & ", avail " & fmtBytes(e.availBytes) & ")  " &
      inodeStr
  lines.add "total (" & $entries.len & " unique mounted filesystem(s)): space=" &
    fmtBytes(sumUsedB) & "/" & fmtBytes(sumTotalB) & " (" & fmtPct(sumUsedB, sumTotalB) &
    ")  inodes_used=" & fmtCount(sumUsedI) &
    (if sumTotalI > 0: "/" & fmtCount(sumTotalI) & " (" & fmtPct(sumUsedI, sumTotalI) & ")" else: "")
  lines.add "note: inodes_used matches `df -i` IUsed and is a fast host estimate of files + directories + symlinks across mounted real filesystems" &
    (if hasZeroInodeFs: " (excluding filesystems with dynamic/unreported inode counts)." else: ".")
  lines.join("\n")

proc walkWorkspaceStats(dfd: cint; depth: int; files, dirs: var int; bytes: var uint64;
                        scanned: var int; capped: var bool) =
  if depth > MaxWorkspaceScanDepth or capped: return
  let dupFd = c_openat(dfd, ".", O_RDONLY or O_CLOEXEC or lO_DIRECTORY)
  if dupFd < 0: return
  let dp = c_fdopendir(dupFd)
  if dp == nil:
    discard posix.close(dupFd)
    return
  var names: seq[string]
  while true:
    let ent = readdir(dp)
    if ent == nil: break
    let name = $cast[cstring](addr ent.d_name[0])
    if name == "." or name == ".." or name == ".git": continue
    names.add name
  discard closedir(dp)
  for name in names:
    if scanned >= MaxWorkspaceScanEntries:
      capped = true
      return
    inc scanned
    var st: Stat
    if c_fstatat(dfd, cstring(name), addr st, lAT_SYMLINK_NOFOLLOW) != 0: continue
    if S_ISLNK(st.st_mode): continue
    if S_ISDIR(st.st_mode):
      inc dirs
      let subFd = c_openat(dfd, cstring(name), O_RDONLY or O_CLOEXEC or lO_NOFOLLOW or lO_DIRECTORY)
      if subFd >= 0:
        walkWorkspaceStats(subFd, depth + 1, files, dirs, bytes, scanned, capped)
        discard posix.close(subFd)
    elif S_ISREG(st.st_mode):
      inc files
      if st.st_size > 0: bytes += uint64(st.st_size)

proc collectWorkspace*(cwd: string): string =
  try:
    let ws = openWorkspace(cwd)
    defer: ws.close()
    var files, dirs, scanned = 0
    var bytes: uint64 = 0
    var capped = false
    walkWorkspaceStats(ws.fd, 0, files, dirs, bytes, scanned, capped)
    result = "workspace: " & ws.path & "\n" &
      "regular_files: " & fmtCount(uint64(files)) &
      "  directories: " & fmtCount(uint64(dirs)) &
      "  total_size: " & fmtBytes(bytes) &
      " (excluding .git and symlinks)"
    if capped:
      result.add "\n[scan capped at " & $MaxWorkspaceScanEntries & " entries]"
  except ConfinementError as e:
    result = "workspace: unavailable (" & e.msg & ")"

proc runSysinfo*(args: JsonNode; cfg: AgentConfig): ToolResult =
  let topic = parseSysinfoTopic(args)
  if not isSysinfoTopic(topic):
    return ToolResult(ok: false, exitCode: 2,
      output: "unknown sysinfo topic '" & topic & "'; allowed: " & SysinfoTopics.join(", "))
  var text = ""
  case topic
  of "os":
    text = collectOs()
  of "cpu":
    text = collectCpu()
  of "memory":
    text = collectMemory()
  of "filesystems", "disk", "inodes":
    text = collectFilesystems()
  of "workspace":
    text = collectWorkspace(cfg.cwd)
  of "summary":
    text = "[os]\n" & collectOs() &
      "\n\n[cpu]\n" & collectCpu() &
      "\n\n[memory]\n" & collectMemory() &
      "\n\n[filesystems]\n" & collectFilesystems() &
      "\n\n[workspace]\n" & collectWorkspace(cfg.cwd)
  else:
    return ToolResult(ok: false, exitCode: 2, output: "unknown sysinfo topic: " & topic)
  ToolResult(
    ok: true,
    output: text,
    exitCode: 0,
    eventKind: "sysinfo.queried",
    eventPayload: %*{"topic": topic, "bytes": text.len}
  )
