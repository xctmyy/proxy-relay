"""
Proxy Relay — 代理中转工具

程序入口模块，负责：
    1. 解析命令行参数（配置文件路径）
    2. 加载并验证 YAML 配置文件
    3. 初始化日志系统
    4. 根据配置创建并启动所有中继服务器

使用方法:
    python main.py                    # 使用默认配置文件 config.yaml
    python main.py -c my_config.yaml  # 指定配置文件
"""

# ============================================================
# 标准库导入
# ============================================================
import argparse
import asyncio
import os
import sys
from typing import Optional

# ============================================================
# 第三方库导入
# ============================================================
import yaml

# ============================================================
# 项目内部模块导入
# ============================================================
from relay.http_relay import HTTPRelayServer
from relay.socks5_relay import SOCKS5RelayServer
from utils.logger import setup_logger


# ============================================================
# 配置加载
# ============================================================
def load_config(config_path: str) -> dict:
    """
    加载并验证 YAML 配置文件。

    Args:
        config_path: 配置文件的绝对或相对路径。

    Returns:
        解析后的配置字典。

    Raises:
        SystemExit: 配置文件不存在或格式不正确时退出程序。
    """
    # 检查配置文件是否存在
    if not os.path.exists(config_path):
        print(f"错误: 配置文件不存在: {config_path}")
        sys.exit(1)

    # 读取并解析 YAML 文件
    with open(config_path, "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    # 验证配置的基本结构：必须包含 'relays' 列表
    if not config or "relays" not in config:
        print("错误: 配置文件缺少 'relays' 配置项")
        sys.exit(1)

    if not isinstance(config["relays"], list) or len(config["relays"]) == 0:
        print("错误: 'relays' 配置项必须是非空列表")
        sys.exit(1)

    return config


# ============================================================
# 中继服务器工厂
# ============================================================
def create_relay_server(relay_config: dict, settings: dict):
    """
    根据中继配置创建对应的服务器实例。

    根据 listen_protocol 字段决定创建 HTTP 还是 SOCKS5 中继服务器。

    Args:
        relay_config: 单条中继规则的配置字典。
        settings: 全局设置字典（buffer_size, connect_timeout 等）。

    Returns:
        HTTPRelayServer 或 SOCKS5RelayServer 实例。

    Raises:
        ValueError: listen_protocol 不是 'http' 或 'socks5'。
    """
    listen_protocol = relay_config.get("listen_protocol", "http").lower()

    if listen_protocol == "http":
        return HTTPRelayServer(relay_config, settings)
    elif listen_protocol == "socks5":
        return SOCKS5RelayServer(relay_config, settings)
    else:
        raise ValueError(
            f"不支持的监听协议: '{listen_protocol}'，仅支持 http / socks5"
        )


# ============================================================
# 异步主函数
# ============================================================
async def main(config_path: str) -> None:
    """
    异步主函数：加载配置 → 初始化日志 → 创建服务器 → 并发启动。

    Args:
        config_path: 配置文件路径。
    """
    # ------ 1. 加载配置 ------
    config = load_config(config_path)

    # ------ 2. 初始化日志 ------
    log_config: dict = config.get("logging", {})
    logger = setup_logger(
        name="proxy-relay",
        level=log_config.get("level", "INFO"),
        log_file=log_config.get("file", None),
    )

    # ------ 3. 读取全局设置 ------
    settings: dict = config.get("settings", {})

    # ------ 4. 遍历配置，创建所有中继服务器 ------
    servers: list = []
    for relay_cfg in config.get("relays", []):
        try:
            server = create_relay_server(relay_cfg, settings)
            servers.append(server)

            # 输出已配置的中继信息
            upstream_cfg = relay_cfg.get("upstream", {})
            logger.info(
                f"已配置中继: {relay_cfg.get('name', 'unnamed')} "
                f"(监听: {relay_cfg.get('listen_protocol', '?')}"
                f":{relay_cfg.get('listen_port', '?')} "
                f"-> 上游: {upstream_cfg.get('type', 'direct')})"
            )
        except Exception as e:
            logger.error(f"配置中继失败: {e}")
            continue

    # 如果没有成功创建任何服务器，退出程序
    if not servers:
        logger.error("没有有效的中继服务器配置，程序退出")
        sys.exit(1)

    logger.info(f"共 {len(servers)} 个中继服务器即将启动")
    logger.info("=" * 50)

    # ------ 5. 并发启动所有服务器 ------
    # 每个 server.start() 返回一个协程，用 create_task 并发运行
    tasks = [asyncio.create_task(server.start()) for server in servers]

    try:
        await asyncio.gather(*tasks)
    except KeyboardInterrupt:
        logger.info("收到退出信号，正在关闭...")
    except Exception as e:
        logger.error(f"运行异常: {e}")


# ============================================================
# 程序入口
# ============================================================
if __name__ == "__main__":
    # 定义命令行参数
    parser = argparse.ArgumentParser(
        description="Proxy Relay - HTTP/SOCKS5 代理中转工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
    python main.py                          使用默认配置文件 config.yaml
    python main.py -c /path/to/config.yaml  指定配置文件
        """,
    )
    parser.add_argument(
        "-c",
        "--config",
        default="config.yaml",
        help="配置文件路径 (默认: config.yaml)",
    )

    args = parser.parse_args()

    # 如果配置文件路径是相对路径，则转换为基于脚本目录的绝对路径
    if not os.path.isabs(args.config):
        base_dir = os.path.dirname(os.path.abspath(__file__))
        args.config = os.path.join(base_dir, args.config)

    # 运行异步主函数
    try:
        asyncio.run(main(args.config))
    except KeyboardInterrupt:
        print("\n程序已退出")
