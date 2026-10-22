# -*- coding: utf-8 -*-
"""
LinYuanClaw - 硬件指纹模块
提供设备唯一标识和硬件信息，用于授权验证。

兼容性说明：
- 优先使用 PowerShell Get-CimInstance（Win10/Win11 均支持）
  - 所有查询合并为一次 PowerShell 调用，启动开销只付一次
- 回退使用 wmic（Win10 可用，Win11 25H2+ 已移除）
"""
import hashlib
import json
import subprocess
import logging

logger = logging.getLogger("auth")

# ==================== 一次性 CIM 批量查询 ====================

# CIM 查询结果缓存（首次调用后永久缓存）
_cim_cache = None

# PowerShell 脚本：一次调用获取所有硬件信息，以 JSON 返回
_CIM_BATCH_SCRIPT = r"""
$r = @{}
try { $r.cpuId = (Get-CimInstance Win32_Processor).ProcessorId } catch {}
try { $r.boardSerial = (Get-CimInstance Win32_BaseBoard).SerialNumber } catch {}
try { $r.diskSerial = (Get-CimInstance Win32_DiskDrive)[0].SerialNumber } catch {}
try { $r.cpuName = (Get-CimInstance Win32_Processor).Name } catch {}
try { $r.totalMem = (Get-CimInstance Win32_OperatingSystem).TotalVisibleMemorySize } catch {}
try { $r.pcName = (Get-CimInstance Win32_ComputerSystemProduct).Name } catch {}
$r | ConvertTo-Json -Compress
"""


def _fetch_cim_batch() -> dict:
    """一次性 PowerShell 调用获取所有硬件信息（JSON），返回字典"""
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-Command", _CIM_BATCH_SCRIPT],
            capture_output=True, text=True, timeout=10,
        )
        if result.returncode == 0 and result.stdout.strip():
            data = json.loads(result.stdout)
            logger.debug("CIM 批量查询成功: %s", list(data.keys()))
            return data
    except (json.JSONDecodeError, subprocess.TimeoutExpired) as e:
        logger.debug("CIM 批量查询失败: %s", e)
    except Exception as e:
        logger.debug("CIM 批量查询异常: %s", e)
    return {}


def _get_cim_cache() -> dict:
    """获取 CIM 缓存，首次调用时批量查询并缓存"""
    global _cim_cache
    if _cim_cache is None:
        _cim_cache = _fetch_cim_batch()
        if not _cim_cache:
            logger.info("CIM 批量查询无结果，后续将使用 wmic 兜底")
    return _cim_cache


# ==================== wmic 兜底（Win10 兼容） ====================

def _wmic(query: str) -> str:
    """执行 WMIC 查询并返回第一条结果（兜底方案，Win11 25H2+ 不可用）"""
    try:
        result = subprocess.run(
            ["wmic", *query.split()],
            capture_output=True, text=True, timeout=5,
            encoding="gbk", errors="replace"
        )
        lines = result.stdout.strip().splitlines()
        values = []
        for line in lines[1:]:
            v = line.strip()
            if v:
                values.append(v)
        return values[0] if values else ""
    except Exception:
        return ""


# ==================== 统一查询入口 ====================

def _hw_get(key: str, wmic_query: str) -> str:
    """统一硬件查询：优先从 CIM 缓存取，兜底 wmic

    Args:
        key: CIM 批量查询结果中的键名（如 cpuId, boardSerial 等）
        wmic_query: wmic 兜底查询语句
    """
    # 优先 CIM
    cache = _get_cim_cache()
    if cache:
        value = cache.get(key, "")
        if value and str(value).strip():
            return str(value).strip()
    # 兜底 wmic
    return _wmic(wmic_query)


# ==================== 对外接口 ====================

def get_hardware_id() -> str:
    """生成基于硬件的唯一标识（CPU + 主板 + 磁盘）"""
    try:
        parts = []

        # CPU ProcessorId
        cpu = _hw_get("cpuId", "cpu get processorid")
        if cpu:
            parts.append(cpu.strip())

        # 主板序列号
        board = _hw_get("boardSerial", "baseboard get serialnumber")
        if board:
            parts.append(board.strip())

        # 系统驱动器序列号
        disk = _hw_get("diskSerial", "diskdrive get serialnumber")
        if disk:
            parts.append(disk.strip())

        combined = "|".join(parts)
        if combined:
            hwid = hashlib.sha256(combined.encode("utf-8", errors="replace")).hexdigest()[:32]
            logger.info("硬件指纹生成成功: %s", hwid)
            return hwid
        else:
            logger.warning("硬件指纹生成失败: 所有硬件查询均返回空")
    except Exception as e:
        logger.error("生成硬件指纹异常: %s", e)

    return ""


def get_hardware_info() -> dict:
    """获取硬件信息摘要"""
    info = {}
    try:
        cpu_name = _hw_get("cpuName", "cpu get name")
        if cpu_name:
            info["cpu"] = cpu_name.strip()

        total_mem = _hw_get("totalMem", "os get totalvisiblememorysize")
        if total_mem:
            try:
                info["memory_mb"] = int(str(total_mem).strip()) // 1024
            except ValueError:
                pass

        computer_name = _hw_get("pcName", "csproduct get name")
        if computer_name:
            info["computer"] = computer_name.strip()
    except Exception as e:
        logger.error("获取硬件信息异常: %s", e)

    return info
