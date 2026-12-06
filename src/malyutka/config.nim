import std/[json, os, posix, strutils]
import ./[types, latch]

var lO_NONBLOCK {.importc: "O_NONBLOCK", header: "<fcntl.h>".}: cint
const MaxConfigFileBytes = 256 * 1024

proc parseTheme*(s: string): Theme =
  case s.toLowerAscii
  of "warsaw", "wp", "green": thWarsaw
  of "nato", "amber": thNato
  of "plain", "none": thPlain
  else: raise newException(ValueError, "unknown theme: " & s)

proc parseApprovalMode*(s: string): ApprovalMode =
  case s.toLowerAscii
  of "deny": amDeny
  of "stdin": amStdin
  of "tty": amTty
  of "off": amOff
  else: raise newException(ValueError, "unknown approvals mode: " & s)

proc parseCgroupMode*(s: string): CgroupMode =
  case s.toLowerAscii
  of "auto": cmAuto
  of "require": cmRequire
  of "off": cmOff
  else: raise newException(ValueError, "unknown cgroups mode: " & s)

proc defaultConfig*(): AgentConfig =
  result = baseConfig()
  result.cwd = getCurrentDir()
  result.theme = thWarsaw
  result.contextWindow = 32768
  result.providerName = getEnv("MALYUTKA_PROVIDER", "mock")
  result.model = getEnv("MALYUTKA_MODEL", "qwen3.5:latest")
  result.baseUrl = getEnv("MALYUTKA_BASE_URL", "http://127.0.0.1:11434")
  result.apiKey = getEnv("MALYUTKA_API_KEY", "")

proc readConfigFile(path: string): string =
  let fd = posix.open(cstring(path), O_RDONLY or lO_NONBLOCK or O_CLOEXEC)
  if fd < 0:
    raise newException(IOError, "config file not found: " & path)
  defer: discard posix.close(fd)
  var st: Stat
  if fstat(fd, st) != 0 or not S_ISREG(st.st_mode):
    raise newException(IOError, "config path is not a regular file: " & path)
  if st.st_size > MaxConfigFileBytes:
    raise newException(IOError, "config file exceeds " & $MaxConfigFileBytes & " bytes")
  var buf: array[4096, char]
  while true:
    let n = posix.read(fd, addr buf[0], buf.len)
    if n < 0:
      if errno == EINTR: continue
      raise newException(IOError, "cannot read config file: " & $strerror(errno))
    if n == 0: break
    if result.len + n > MaxConfigFileBytes:
      raise newException(IOError, "config file exceeds " & $MaxConfigFileBytes & " bytes")
    for i in 0 ..< n: result.add buf[i]

proc loadConfig*(path: string; base = defaultConfig()): AgentConfig =
  result = base
  var j: JsonNode
  try: j = parseJson(readConfigFile(path))
  except JsonParsingError as e:
    raise newException(ValueError, "invalid JSON in config file: " & e.msg)
  if j.kind != JObject:
    raise newException(ValueError, "config file must be a JSON object")
  if j.hasKey("provider"): result.providerName = j["provider"].getStr
  if j.hasKey("model"): result.model = j["model"].getStr
  if j.hasKey("baseUrl"): result.baseUrl = j["baseUrl"].getStr
  if j.hasKey("apiKeyEnv"):
    result.apiKey = getEnv(j["apiKeyEnv"].getStr, result.apiKey)
  if j.hasKey("maxSteps"): result.maxSteps = j["maxSteps"].getInt
  if j.hasKey("allowShell"): result.allowShell = j["allowShell"].getBool
  if j.hasKey("allowFiles"): result.allowFiles = j["allowFiles"].getBool
  if j.hasKey("allowWeb"): result.allowWeb = j["allowWeb"].getBool
  if j.hasKey("allowSysinfo"): result.allowSysinfo = j["allowSysinfo"].getBool
  if j.hasKey("allowNetdiag"): result.allowNetdiag = j["allowNetdiag"].getBool
  if j.hasKey("allowNetrepair"): result.allowNetrepair = j["allowNetrepair"].getBool
  if j.hasKey("netrepairSock"): result.netrepairSock = j["netrepairSock"].getStr
  if j.hasKey("netrepairTimeoutSec"): result.netrepairTimeoutSec = j["netrepairTimeoutSec"].getInt
  if j.hasKey("allowSkills"): result.allowSkills = j["allowSkills"].getBool
  if j.hasKey("allowMcp"): result.allowMcp = j["allowMcp"].getBool
  if j.hasKey("allowProcess"): result.allowProcess = j["allowProcess"].getBool
  if j.hasKey("cgroups"): result.cgroupMode = parseCgroupMode(j["cgroups"].getStr)
  if j.hasKey("limitMemoryMb"): result.limitMemoryMb = j["limitMemoryMb"].getInt
  if j.hasKey("limitPids"): result.limitPids = j["limitPids"].getInt
  if j.hasKey("maxProcesses"): result.maxProcesses = j["maxProcesses"].getInt
  if j.hasKey("contextWindow"): result.contextWindow = j["contextWindow"].getInt
  if j.hasKey("allowMemory"): result.allowMemory = j["allowMemory"].getBool
  if j.hasKey("personality"): result.personality = j["personality"].getStr.toLowerAscii
  if j.hasKey("approvals"): result.approvals = parseApprovalMode(j["approvals"].getStr)
  if j.hasKey("approvalTimeoutSec"): result.approvalTimeoutSec = j["approvalTimeoutSec"].getInt
  if j.hasKey("unconfinedHost"): result.unconfinedHost = j["unconfinedHost"].getBool
  if j.hasKey("shellTimeoutSec"): result.shellTimeoutSec = j["shellTimeoutSec"].getInt
  if j.hasKey("maxOutputBytes"): result.maxOutputBytes = j["maxOutputBytes"].getInt
  if j.hasKey("repeatLimit"): result.repeatLimit = j["repeatLimit"].getInt
  if j.hasKey("requestTimeoutSec"): result.requestTimeoutSec = j["requestTimeoutSec"].getInt
  if j.hasKey("providerRetries"): result.providerRetries = j["providerRetries"].getInt
  if j.hasKey("theme"): result.theme = parseTheme(j["theme"].getStr)
  if j.hasKey("askFrom"):
    result.askEnabled = true
    result.askFrom = parseEffect(j["askFrom"].getStr)
  if j.hasKey("mandates"): result.mandates = j["mandates"].getBool
  if j.hasKey("scopeMissLimit"): result.scopeMissLimit = j["scopeMissLimit"].getInt
  if result.maxSteps < 1: raise newException(ValueError, "maxSteps must be >= 1")
  if result.shellTimeoutSec < 1: raise newException(ValueError, "shellTimeoutSec must be >= 1")
  if result.requestTimeoutSec < 1: raise newException(ValueError, "requestTimeoutSec must be >= 1")
  if result.maxOutputBytes < 1: raise newException(ValueError, "maxOutputBytes must be >= 1")
  if result.approvalTimeoutSec < 1: raise newException(ValueError, "approvalTimeoutSec must be >= 1")
  if result.maxProcesses < 1: raise newException(ValueError, "maxProcesses must be >= 1")
  if result.repeatLimit < 0: raise newException(ValueError, "repeatLimit must be >= 0")
  if result.contextWindow < 0: raise newException(ValueError, "contextWindow must be >= 0")
  if result.limitMemoryMb < 0: raise newException(ValueError, "limitMemoryMb must be >= 0")
  if result.limitPids < 0: raise newException(ValueError, "limitPids must be >= 0")
  if result.scopeMissLimit < 0: raise newException(ValueError, "scopeMissLimit must be >= 0")
  if result.providerRetries < 0: raise newException(ValueError, "providerRetries must be >= 0")
  if result.netrepairTimeoutSec < 1: raise newException(ValueError, "netrepairTimeoutSec must be >= 1")
