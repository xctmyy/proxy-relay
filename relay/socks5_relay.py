"""
SOCKS5 代理中继模块 (relay/socks5_relay.py)

职责：
    实现一个本地 SOCKS5 代理服务器（无认证），接收客户端的 SOCKS5 请求，
    通过上游代理（或直连）转发到目标服务器。

协议实现：
    - SOCKS5 握手（RFC 1928）：本地不接受认证，回复 NO AUTHENTICATION REQUIRED
    - SOCKS5 CONNECT 请求：解析目标地址，通过上游建立连接
    - 地址类型支持：IPv4 (0x01)、域名 (0x03)、IPv6 (0x04)

本地端特性：
    - 无需密码认证，任何支持 SOCKS5 代理的客户端均可连接
    - 仅支持 CONNECT 命令（不支持 BIND 和 UDP ASSOCIATE）

核心类：
    SOCKS5RelayServer — SOCKS5 代理中继服务器
"""

# ============================================================
# 标准库导入
# ============================================================
import asyncio
import logging
import socket
import struct
from typing import Optional, Tuple

# ============================================================
# 项目内部模块导入
# ============================================================
from relay.upstream import create_upstream_connection, UpstreamError

# ============================================================
# 日志配置
# ============================================================
logger = logging.getLogger("proxy-relay.socks5")


# ============================================================
# SOCKS5 协议常量
# ============================================================

# 版本
SOCKS5_VERSION = 0x05

# 认证方法
AUTH_NO_AUTHENTICATION = 0x00   # 无认证
AUTH_USERNAME_PASSWORD = 0x02   # 用户名/密码认证
AUTH_NO_ACCEPTABLE = 0xFF       # 无可接受的认证方法

# 命令
CMD_CONNECT = 0x01              # CONNECT 命令

# 地址类型
ATYP_IPV4 = 0x01                # IPv4 地址（4字节）
ATYP_DOMAIN = 0x03              # 域名（1字节长度 + N字节域名）
ATYP_IPV6 = 0x04                # IPv6 地址（16字节）

# 响应码 (REP)
REP_SUCCESS = 0x00              # 成功
REP_GENERAL_FAILURE = 0x01      # 一般性服务器故障
REP_NOT_ALLOWED = 0x02          # 规则不允许
REP_NETWORK_UNREACHABLE = 0x03  # 网络不可达
REP_HOST_UNREACHABLE = 0x04     # 主机不可达
REP_CONNECTION_REFUSED = 0x05   # 连接被拒绝
REP_TTL_EXPIRED = 0x06          # TTL 过期
REP_COMMAND_NOT_SUPPORTED = 0x07  # 命令不支持
REP_ADDR_TYPE_NOT_SUPPORTED = 0x08  # 地址类型不支持


class SOCKS5RelayServer:
    """
    SOCKS5 代理中继服务器（本地无认证）。

    监听本地端口，接收客户端的 SOCKS5 连接请求，
    通过上游代理建立到目标的连接并进行数据转发。

    Attributes:
        name: 中继名称，用于日志标识。
        listen_host: 本地监听地址。
        listen_port: 本地监听端口。
        upstream_config: 上游代理配置字典。
        buffer_size: 数据转发缓冲区大小（字节）。
        connect_timeout: 连接超时时间（秒）。
        max_clients: 最大并发连接数。
    """

    def __init__(self, config: dict, settings: dict) -> None:
        """
        初始化 SOCKS5 中继服务器。

        Args:
            config: 当前中继规则的配置字典。
            settings: 全局设置字典（buffer_size, connect_timeout 等）。
        """
        # 从配置中提取中继参数
        self.name: str = config.get("name", "SOCKS5-Relay")
        self.listen_host: str = config.get("listen_host", "0.0.0.0")
        self.listen_port: int = config.get("listen_port", 1080)
        self.upstream_config: dict = config.get("upstream", {"type": "direct"})

        # 从全局设置中提取转发参数
        self.buffer_size: int = settings.get("buffer_size", 65536)
        self.connect_timeout: int = settings.get("connect_timeout", 30)
        self.max_clients: int = settings.get("max_clients", 500)

        # 内部状态
        self._server: Optional[asyncio.AbstractServer] = None
        self._active_connections: int = 0

    # ================================================================
    # 服务器生命周期
    # ================================================================
    async def start(self) -> None:
        """
        启动 SOCKS5 代理服务器并开始监听客户端连接。

        使用 asyncio.start_server() 创建 TCP 服务器，
        每个客户端连接交由 _handle_client() 处理。
        """
        self._server = await asyncio.start_server(
            self._handle_client,
            self.listen_host,
            self.listen_port,
        )

        # 获取实际绑定的地址
        addr = self._server.sockets[0].getsockname()
        logger.info(f"[{self.name}] SOCKS5 代理监听中: {addr[0]}:{addr[1]}")

        async with self._server:
            await self._server.serve_forever()

    # ================================================================
    # 客户端连接处理
    # ================================================================
    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        """
        处理单个 SOCKS5 客户端连接。

        完整流程：
            阶段1: 握手 — 接收客户端支持的认证方法，回复 NO AUTH
            阶段2: 请求解析 — 读取 CONNECT 命令和目标地址
            阶段3: 上游连接 — 通过上游代理连接到目标
            阶段4: 响应 — 向客户端发送成功/失败响应
            阶段5: 数据转发 — 双向数据中继

        Args:
            reader: 客户端读取流。
            writer: 客户端写入流。
        """
        # 获取客户端地址信息
        client_addr = writer.get_extra_info("peername")
        client_str = (
            f"{client_addr[0]}:{client_addr[1]}" if client_addr else "unknown"
        )

        # 检查连接数限制
        if self._active_connections >= self.max_clients:
            logger.warning(
                f"[{self.name}] 达到最大连接数限制 ({self.max_clients})，"
                f"拒绝连接: {client_str}"
            )
            writer.close()
            return

        self._active_connections += 1
        logger.info(
            f"[{self.name}] 新连接: {client_str} "
            f"(当前连接数: {self._active_connections})"
        )

        try:
            # ============================================================
            # 阶段1: SOCKS5 握手
            # ============================================================
            # 客户端发送: VER(1) | NMETHODS(1) | METHODS(N)
            greeting = await asyncio.wait_for(
                reader.readexactly(2),
                timeout=self.connect_timeout,
            )

            # 验证 SOCKS5 版本号
            if greeting[0] != SOCKS5_VERSION:
                logger.warning(
                    f"[{self.name}] 非 SOCKS5 协议 "
                    f"(版本: {greeting[0]}): {client_str}"
                )
                return

            # 读取客户端支持的认证方法列表
            n_methods = greeting[1]
            _methods = await asyncio.wait_for(
                reader.readexactly(n_methods),
                timeout=self.connect_timeout,
            )

            # 本地不接受认证，直接回复 NO AUTHENTICATION REQUIRED
            # 服务器响应: VER(1) | METHOD(1)
            writer.write(bytes([SOCKS5_VERSION, AUTH_NO_AUTHENTICATION]))
            await writer.drain()
            logger.debug(f"[{self.name}] SOCKS5 握手完成: {client_str}")

            # ============================================================
            # 阶段2: 解析客户端请求
            # ============================================================
            # 客户端请求: VER(1) | CMD(1) | RSV(1) | ATYP(1) | DST.ADDR(var) | DST.PORT(2)
            request_header = await asyncio.wait_for(
                reader.readexactly(4),
                timeout=self.connect_timeout,
            )

            # 再次验证版本号
            if request_header[0] != SOCKS5_VERSION:
                return

            cmd = request_header[1]          # 命令类型
            # request_header[2] 是保留字节 (RSV)，必须为 0x00
            addr_type = request_header[3]    # 地址类型

            # 仅支持 CONNECT 命令
            if cmd != CMD_CONNECT:
                logger.warning(
                    f"[{self.name}] 不支持的 SOCKS5 命令: "
                    f"0x{cmd:02x} from {client_str}"
                )
                await self._send_reply(writer, REP_COMMAND_NOT_SUPPORTED, addr_type)
                return

            # 解析目标地址和端口
            target_host, target_port = await self._parse_address(reader, addr_type)
            if target_host is None:
                await self._send_reply(writer, REP_ADDR_TYPE_NOT_SUPPORTED, addr_type)
                return

            logger.debug(
                f"[{self.name}] SOCKS5 请求: "
                f"{client_str} -> {target_host}:{target_port}"
            )

            # ============================================================
            # 阶段3: 通过上游代理连接目标
            # ============================================================
            try:
                upstream_reader, upstream_writer = await create_upstream_connection(
                    self.upstream_config,
                    target_host,
                    target_port,
                    self.connect_timeout,
                )

                # 发送成功响应给客户端
                await self._send_reply(writer, REP_SUCCESS, ATYP_IPV4)

                logger.info(
                    f"[{self.name}] SOCKS5 隧道建立: "
                    f"{client_str} -> {target_host}:{target_port}"
                )

                # ============================================================
                # 阶段4: 双向数据中继
                # ============================================================
                await self._relay_data(
                    reader, writer,
                    upstream_reader, upstream_writer,
                    client_str,
                )

            except UpstreamError as e:
                logger.error(
                    f"[{self.name}] 上游连接失败 "
                    f"({client_str} -> {target_host}:{target_port}): {e}"
                )
                await self._send_reply(writer, REP_CONNECTION_REFUSED, ATYP_IPV4)

            except asyncio.TimeoutError:
                logger.error(
                    f"[{self.name}] 上游连接超时 "
                    f"({client_str} -> {target_host}:{target_port})"
                )
                await self._send_reply(writer, REP_TTL_EXPIRED, ATYP_IPV4)

        # ============================================================
        # 异常处理
        # ============================================================
        except asyncio.TimeoutError:
            logger.warning(f"[{self.name}] 客户端超时: {client_str}")
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            logger.debug(f"[{self.name}] 客户端断开: {client_str}")
        except asyncio.IncompleteReadError:
            logger.debug(f"[{self.name}] 客户端读取不完整: {client_str}")
        except Exception as e:
            logger.error(f"[{self.name}] 处理客户端异常 {client_str}: {e}")
        finally:
            # 清理连接资源
            self._active_connections -= 1
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    # ================================================================
    # SOCKS5 地址解析
    # ================================================================
    async def _parse_address(
        self,
        reader: asyncio.StreamReader,
        addr_type: int,
    ) -> Tuple[Optional[str], Optional[int]]:
        """
        解析 SOCKS5 请求中的目标地址和端口。

        根据地址类型 (ATYP) 读取不同长度的地址数据：
            - 0x01 (IPv4): 读取 4 字节地址
            - 0x03 (域名): 读取 1 字节长度 + N 字节域名
            - 0x04 (IPv6): 读取 16 字节地址

        端口始终为 2 字节，网络字节序 (big-endian)。

        Args:
            reader: 客户端读取流。
            addr_type: 地址类型字节 (ATYP)。

        Returns:
            (host, port) 元组。解析失败时返回 (None, None)。
        """
        try:
            if addr_type == ATYP_IPV4:
                # ---- IPv4 地址: 4 字节 ----
                addr_data = await asyncio.wait_for(
                    reader.readexactly(4),
                    timeout=self.connect_timeout,
                )
                host = socket.inet_ntoa(addr_data)

            elif addr_type == ATYP_DOMAIN:
                # ---- 域名: 1 字节长度 + N 字节域名 ----
                domain_len_data = await asyncio.wait_for(
                    reader.readexactly(1),
                    timeout=self.connect_timeout,
                )
                domain_len = domain_len_data[0]
                domain_data = await asyncio.wait_for(
                    reader.readexactly(domain_len),
                    timeout=self.connect_timeout,
                )
                host = domain_data.decode("utf-8")

            elif addr_type == ATYP_IPV6:
                # ---- IPv6 地址: 16 字节 ----
                addr_data = await asyncio.wait_for(
                    reader.readexactly(16),
                    timeout=self.connect_timeout,
                )
                host = socket.inet_ntop(socket.AF_INET6, addr_data)

            else:
                # 不支持的地址类型
                return None, None

            # ---- 读取端口号: 2 字节，网络字节序 ----
            port_data = await asyncio.wait_for(
                reader.readexactly(2),
                timeout=self.connect_timeout,
            )
            port = struct.unpack("!H", port_data)[0]

            return host, port

        except (asyncio.TimeoutError, asyncio.IncompleteReadError):
            return None, None

    # ================================================================
    # SOCKS5 响应发送
    # ================================================================
    async def _send_reply(
        self,
        writer: asyncio.StreamWriter,
        reply_code: int,
        bind_addr_type: int = ATYP_IPV4,
    ) -> None:
        """
        发送 SOCKS5 响应给客户端。

        响应格式 (RFC 1928):
            VER(1) | REP(1) | RSV(1) | ATYP(1) | BND.ADDR(var) | BND.PORT(2)

        对于 CONNECT 命令，BND.ADDR 和 BND.PORT 填入全零即可。

        Args:
            writer: 客户端写入流。
            reply_code: 响应码 (REP)，0x00 表示成功。
            bind_addr_type: 绑定地址类型，默认 IPv4。
        """
        if bind_addr_type == ATYP_IPV4:
            # IPv4: 4字节地址(全零) + 2字节端口(全零)
            reply = bytes([
                SOCKS5_VERSION, reply_code, 0x00, ATYP_IPV4,
                0x00, 0x00, 0x00, 0x00,  # BND.ADDR
                0x00, 0x00,               # BND.PORT
            ])

        elif bind_addr_type == ATYP_DOMAIN:
            # 域名: 1字节长度(0) + 0字节域名 + 2字节端口(全零)
            reply = bytes([
                SOCKS5_VERSION, reply_code, 0x00, ATYP_DOMAIN,
                0x00,                     # 域名长度为 0
                0x00, 0x00,               # BND.PORT
            ])

        elif bind_addr_type == ATYP_IPV6:
            # IPv6: 16字节地址(全零) + 2字节端口(全零)
            reply = bytes([SOCKS5_VERSION, reply_code, 0x00, ATYP_IPV6])
            reply += b"\x00" * 16  # BND.ADDR
            reply += b"\x00\x00"   # BND.PORT

        else:
            # 兜底: 使用 IPv4 格式
            reply = bytes([
                SOCKS5_VERSION, reply_code, 0x00, ATYP_IPV4,
                0x00, 0x00, 0x00, 0x00,
                0x00, 0x00,
            ])

        writer.write(reply)
        await writer.drain()

    # ================================================================
    # 双向数据中继
    # ================================================================
    async def _relay_data(
        self,
        client_reader: asyncio.StreamReader,
        client_writer: asyncio.StreamWriter,
        upstream_reader: asyncio.StreamReader,
        upstream_writer: asyncio.StreamWriter,
        client_str: str,
    ) -> None:
        """
        双向数据中继，在客户端和上游之间转发数据。

        同时启动两个方向的异步数据转发：
            - 客户端 → 上游（上行）
            - 上游 → 客户端（下行）

        任一方向的数据流结束时，关闭整个隧道。

        Args:
            client_reader: 客户端读取流。
            client_writer: 客户端写入流。
            upstream_reader: 上游读取流。
            upstream_writer: 上游写入流。
            client_str: 客户端地址字符串（用于日志）。
        """

        async def forward(
            src_reader: asyncio.StreamReader,
            dst_writer: asyncio.StreamWriter,
            direction: str,
        ) -> None:
            """
            单向数据转发协程。

            Args:
                src_reader: 源端读取流。
                dst_writer: 目标端写入流。
                direction: 转发方向描述（用于日志）。
            """
            try:
                while True:
                    data = await src_reader.read(self.buffer_size)
                    if not data:
                        break  # 源端关闭连接
                    dst_writer.write(data)
                    await dst_writer.drain()
            except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
                pass  # 对端已断开，属于正常情况
            except Exception as e:
                logger.debug(
                    f"[{self.name}] 数据转发异常 "
                    f"({client_str} {direction}): {e}"
                )
            finally:
                try:
                    dst_writer.close()
                except Exception:
                    pass

        # 并发启动双向转发
        await asyncio.gather(
            forward(client_reader, upstream_writer, "client→upstream"),
            forward(upstream_reader, client_writer, "upstream→client"),
            return_exceptions=True,
        )

        logger.debug(f"[{self.name}] SOCKS5 隧道关闭: {client_str}")
