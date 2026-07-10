"""
日志工具模块 (utils/logger.py)

职责：
    提供统一的日志配置功能，支持同时输出到控制台和文件。
    所有模块共享相同的日志格式和配置风格。

对外接口：
    setup_logger() — 配置并返回 Logger 实例

日志格式：
    2024-01-15 14:30:22 [INFO] [proxy-relay.http] 新连接: 192.168.1.100:54321
"""

# ============================================================
# 标准库导入
# ============================================================
import logging
import sys
from typing import Optional


def setup_logger(
    name: str,
    level: str = "INFO",
    log_file: Optional[str] = None,
) -> logging.Logger:
    """
    配置并返回一个 Logger 实例。

    首次调用时为指定名称的 Logger 添加 Handler（控制台 + 可选文件），
    后续调用同一名称的 Logger 时直接返回已有实例（避免重复添加 Handler）。

    Args:
        name: Logger 名称，通常使用 "proxy-relay" 或其子名称
              （如 "proxy-relay.http", "proxy-relay.socks5"）。
        level: 日志级别字符串，可选值：
               "DEBUG" / "INFO" / "WARNING" / "ERROR" / "CRITICAL"。
               默认 "INFO"。
        log_file: 日志文件路径。为 None 时仅输出到控制台。
                  默认 None。

    Returns:
        配置完成的 logging.Logger 实例。
    """
    # 获取或创建 Logger 实例
    logger = logging.getLogger(name)

    # 设置日志级别
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))

    # 防止重复添加 Handler（Logger 是全局单例）
    if logger.handlers:
        return logger

    # 定义统一的日志格式
    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    # ---- 添加控制台 Handler ----
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.DEBUG)  # 控制台显示所有级别
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)

    # ---- 添加文件 Handler（如果配置了日志文件） ----
    if log_file:
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)  # 文件记录所有级别
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    return logger
