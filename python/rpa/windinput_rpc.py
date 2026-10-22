"""
WindInput RPC 客户端 — 供 Lin渊Claw 后端调用
通过命名管道连接 WindInput 引擎，查询五笔编码

核心功能：
- get_wubi_code(word, schema_id) → 查询单个字的五笔编码
- batch_encode(words, schema_id) → 批量查询编码
- get_status() → 获取当前输入法状态
- list_schemas() → 列出所有方案
- set_active_schema(schema_id) → 切换方案

协议: length-prefix 帧 (4字节大端长度头 + JSON载荷)
管道: Win32 named pipe (wind_input_rpc)
"""
import struct
import json
import ctypes
import time
import sys
import logging
from typing import Optional

logger = logging.getLogger(__name__)

kernel32 = ctypes.windll.kernel32

# Windows 命名管道路径
PIPE_NAME = "\\\\.\\pipe\\wind_input_rpc"
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
OPEN_EXISTING = 3
INVALID_HANDLE = -1

# RPC 协议版本
PROTOCOL_VERSION = 1


class WindInputRPC:
    """WindInput 命名管道 RPC 客户端"""

    def __init__(self, pipe_name: str = PIPE_NAME):
        self.pipe_name = pipe_name
        self._handle = None
        self._msg_id = 0

    def _next_id(self) -> int:
        self._msg_id += 1
        return self._msg_id

    def connect(self) -> bool:
        """连接到 WindInput RPC 管道"""
        if self._handle:
            return True
        hPipe = kernel32.CreateFileW(
            self.pipe_name,
            GENERIC_READ | GENERIC_WRITE,
            0, None,
            OPEN_EXISTING,
            0, None
        )
        if hPipe == INVALID_HANDLE:
            err = kernel32.GetLastError()
            logger.error(f"连接管道失败, 错误码={err}")
            return False
        self._handle = hPipe
        logger.info(f"WindInput RPC 连接成功, 句柄={hPipe}")
        return True

    def disconnect(self):
        """断开连接"""
        if self._handle:
            kernel32.CloseHandle(self._handle)
            self._handle = None

    def _write(self, obj: dict):
        """写入 length-prefix 帧消息"""
        data = json.dumps(obj, ensure_ascii=False).encode('utf-8')
        header = struct.pack('>I', len(data))
        written = ctypes.c_ulong(0)
        ok = kernel32.WriteFile(
            self._handle, header + data,
            len(header) + len(data),
            ctypes.byref(written), None
        )
        if not ok:
            raise RuntimeError(f"写入失败, 错误码={kernel32.GetLastError()}")

    def _read(self) -> dict:
        """读取 length-prefix 帧消息"""
        # 读4字节头
        buf4 = (ctypes.c_ubyte * 4)()
        n = ctypes.c_ulong(0)
        ok = kernel32.ReadFile(self._handle, buf4, 4, ctypes.byref(n), None)
        if not ok or n.value < 4:
            raise RuntimeError(f"读取头失败, 读到{n.value}字节")
        length = struct.unpack('>I', bytes(buf4[:4]))[0]
        if length > 16 * 1024 * 1024:
            raise ValueError(f"消息过大: {length} 字节")
        # 读载荷
        buf = (ctypes.c_ubyte * length)()
        ok = kernel32.ReadFile(self._handle, buf, length, ctypes.byref(n), None)
        if not ok:
            raise RuntimeError(f"读取载荷失败")
        return json.loads(bytes(buf[:n.value]).decode('utf-8'))

    def call(self, method: str, params: dict = None) -> Optional[dict]:
        """发送 RPC 请求并返回结果"""
        if not self._handle:
            if not self.connect():
                return None
        request = {
            "v": PROTOCOL_VERSION,
            "id": self._next_id(),
            "method": method,
            "params": params or {}
        }
        try:
            self._write(request)
            response = self._read()
            if response.get("error"):
                logger.warning(f"RPC 错误: {response['error']}")
                return None
            result = response.get("result")
            if isinstance(result, str):
                return json.loads(result)
            return result
        except Exception as e:
            logger.error(f"RPC 调用失败: {e}")
            self._handle = None  # 连接可能已断开
            return None

    # ====== 业务方法 ======

    def get_status(self) -> Optional[dict]:
        """获取 WindInput 当前状态"""
        return self.call("System.GetStatus")

    def list_schemas(self) -> Optional[list]:
        """列出所有方案"""
        result = self.call("System.ListSchemas")
        if result:
            return result.get("schemas", [])
        return None

    def set_active_schema(self, schema_id: str) -> bool:
        """切换当前方案"""
        result = self.call("Config.SetActiveSchema", {"schema_id": schema_id})
        return result is not None

    def get_wubi_code(self, word: str, schema_id: str = "wubi86") -> Optional[str]:
        """
        查询单个字的五笔编码
        返回编码字符串 (如 "a", "dy", "aaaa")，失败返回 None
        """
        result = self.call("Dict.BatchEncode", {
            "words": [word],
            "schema_id": schema_id
        })
        if result and result.get("results"):
            item = result["results"][0]
            if item.get("status") == "ok":
                return item.get("code", "")
        return None

    def batch_encode(self, words: list, schema_id: str = "wubi86") -> dict:
        """
        批量查询五笔编码
        返回 {字: 编码} 字典，查不到的不会包含在内
        """
        result = self.call("Dict.BatchEncode", {
            "words": words,
            "schema_id": schema_id
        })
        mapping = {}
        if result and result.get("results"):
            for item in result["results"]:
                if item.get("status") == "ok" and item.get("code"):
                    mapping[item["word"]] = item["code"]
        return mapping

    def search_user_words(self, prefix: str, schema_id: str = "", limit: int = 50) -> Optional[dict]:
        """搜索用户词库（编码前缀匹配）"""
        return self.call("Dict.Search", {
            "prefix": prefix,
            "schema_id": schema_id,
            "limit": limit
        })

    def search_by_code(self, code: str, schema_id: str = "") -> Optional[dict]:
        """精确编码查询用户词库"""
        return self.call("Dict.SearchByCode", {
            "prefix": code,
            "schema_id": schema_id
        })

    def add_user_word(self, code: str, text: str, schema_id: str = "", weight: int = 1200) -> bool:
        """添加用户词"""
        result = self.call("Dict.Add", {
            "code": code,
            "text": text,
            "schema_id": schema_id,
            "weight": weight
        })
        return result is not None

    def lookup_candidates(self, code: str, schema_id: str = "wubi86", limit: int = 20) -> Optional[dict]:
        """
        查询给定编码的候选列表（自定义 WindInput 专用）

        调用 Dict.LookupCandidates RPC 方法，返回候选词及其位置。
        使用 SortByNatural 排序（码表原始权重，不受用户词频影响）。

        返回:
          {
            "candidates": [
              {"text": "工", "code": "a", "weight": 9999, "index": 0},
              {"text": "戈", "code": "a", "weight": 9998, "index": 1},
            ],
            "total": 2
          }

        index 含义:
          0 = 第1位候选（按空格选中）
          1 = 第2位候选（按数字2选中）
          2 = 第3位候选（按数字3选中）
          ...以此类推

        如果 WindInput 不是自定义版（没有 LookupCandidates 方法），返回 None。
        """
        return self.call("Dict.LookupCandidates", {
            "code": code,
            "schema_id": schema_id,
            "limit": limit,
        })

    def get_schema_stats(self, schema_id: str) -> Optional[dict]:
        """获取方案统计"""
        return self.call("Dict.GetSchemaStats", {"schema_id": schema_id})


# ====== 便捷全局实例 ======
_client = None

def get_client() -> WindInputRPC:
    """获取全局 WindInput RPC 客户端"""
    global _client
    if _client is None:
        _client = WindInputRPC()
    return _client

def get_wubi_code(word: str, schema_id: str = "wubi86") -> Optional[str]:
    """便捷函数：查询五笔编码"""
    return get_client().get_wubi_code(word, schema_id)

def batch_encode(words: list, schema_id: str = "wubi86") -> dict:
    """便捷函数：批量查询五笔编码"""
    return get_client().batch_encode(words, schema_id)

def lookup_candidates(code: str, schema_id: str = "wubi86", limit: int = 20) -> Optional[dict]:
    """便捷函数：查询候选列表"""
    return get_client().lookup_candidates(code, schema_id, limit)


# ====== 测试 ======
if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    
    client = WindInputRPC()
    if not client.connect():
        print("❌ 无法连接到 WindInput")
        sys.exit(1)
    
    print("✅ WindInput RPC 连接成功!\n")
    
    # 1. 状态
    status = client.get_status()
    print(f"当前方案: {status['schema_id']}, 引擎: {status['engine_type']}")
    
    # 2. 切到 wubi86
    if status['schema_id'] != 'wubi86':
        client.set_active_schema('wubi86')
        print("已切换到 wubi86")
    
    # 3. 编码查询测试
    test_words = ["工", "地", "在", "要", "你好", "中国", "开发", "程序员", "人", "民", "大"]
    print(f"\n--- 编码查询测试 ---")
    for word in test_words:
        code = client.get_wubi_code(word)
        print(f"  {word} → {code or '(未找到)'}")
    
    # 4. 批量查询
    print(f"\n--- 批量查询 ---")
    result = client.batch_encode(["人工智能", "机器学习", "深度学习", "清华大学", "北京大学"])
    for word, code in result.items():
        print(f"  {word} → {code}")
    
    client.disconnect()
    print("\n✅ 测试完成!")
