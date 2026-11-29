import asyncio
from datetime import datetime
import json
import time
import traceback
import uuid
import zlib

from device_python.openable import Openable
from device_python.types import Async
from device_python.log import get_logger

logger = get_logger("esp32_device_base")


class ESP32DeviceBase(Openable):

    def __init__(self):
        super().__init__()
        self.timeout_s = 10
        self.heartbeat_interval_s = 10
        self.lock = asyncio.Lock()
        self.pending_commands: dict[str, asyncio.Future[dict]] = {}
        self.channel: None | str = None
        self.system_info = {}
        self.on_event_callbacks = set[Async]()
        self.serial_number = ""

    async def esp32_readline(self) -> bytes:
        raise NotImplementedError()

    async def esp32_write(self, data: bytes):
        raise NotImplementedError()

    async def on_open(self):

        self.add_task(asyncio.create_task(self.task_receive_line()))
        self.add_task(asyncio.create_task(self.task_heartbeat()))
        self.serial_number = (
            await self.send_command("state_get", {"key": "serial_number"})
        )["result"]["value"]
        self.system_info["serial_number"] = self.serial_number

        try:
            self.system_info["device_name"] = (
                await self.send_command("nvs_get", {"key": "device_name"})
            )["result"]["value"]
        except:
            logger.warning("get device name fail", serial_number=self.serial_number)
            pass
        try:
            system_info = (await self.send_command("system_state_get"))["result"]
            self.system_info["app_version"] = system_info["app_version"]
            self.system_info["build_time"] = system_info["build_time"]
            self.system_info["project_name"] = system_info["project_name"]
        except:
            logger.exception("can't get system info", serial_number=self.serial_number)
            pass
        if self.channel is not None:
            self.system_info["channel"] = self.channel

    async def on_close(self):
        while self.pending_commands:
            _, future = self.pending_commands.popitem()
            future.cancel()

    async def task_receive_line(self):
        while True:
            next_line = await self.esp32_readline()

            try:
                next_line = next_line.decode().strip()
                assert len(next_line) > 8
                json_str = next_line[:-8]
                crc_received = int.from_bytes(
                    bytes.fromhex(next_line[-8:]), byteorder="little", signed=False
                )
                crc_calculated = zlib.crc32(json_str.encode())
                assert (
                    crc_received == crc_calculated
                ), f"{crc_received} != {crc_calculated}"
                json_dict = json.loads(json_str)
                assert isinstance(json_dict, dict)
            except Exception:
                logger.exception("next line decode error")
                continue
            type = json_dict.get("type")
            if type == "response":
                request_id = json_dict.get("request_id")
                if not isinstance(request_id, str):
                    logger.warning("request_id not found in response")
                    continue
                if request_id not in self.pending_commands:
                    logger.warning(f"response {request_id} not pending")
                    continue
                pending_command = self.pending_commands.pop(request_id)
                pending_command.set_result(json_dict)
            elif type == "event":
                for on_event in self.on_event_callbacks:
                    try:
                        await on_event(json_dict)
                    except:
                        pass
            else:
                logger.warning(f"unknown type {type}")

    async def task_heartbeat(self):
        while True:
            try:
                await self.send_command("echo", {"value": "heartbeat"})
                await asyncio.sleep(self.heartbeat_interval_s)
            except:
                logger.warn("Heartbeat timeout", serial_number=self.serial_number)
                await self.close()
                break

    async def send_command(
        self, name: str, params: dict | None = None, assert_success=True
    ):
        assert self.has_opened and not self.has_closed
        async with self.lock:
            request_id = str(uuid.uuid4())
            command = {
                "name": name,
                "parameters": params if params else {},
                "request_id": request_id,
            }
            command_str = json.dumps(command, separators=(",", ":"))
            response_future = asyncio.Future[dict]()
            self.pending_commands[request_id] = response_future
            logger.debug(
                "esp32_send_command",
                device_serial_number=self.serial_number,
                command=command,
            )
            command_bytes = command_str.encode()
            command_bytes += (
                zlib.crc32(command_bytes)
                .to_bytes(length=4, byteorder="little", signed=False)
                .hex()
                .upper()
                .encode()
            )
            start_time_ns = time.perf_counter_ns()
            await self.esp32_write(b"\x02" + command_bytes + b"\x00")
            try:
                response = await asyncio.wait_for(response_future, self.timeout_s)
            except TimeoutError as e:
                logger.warn(
                    "esp32_command_response_timeout",
                    command=command,
                    serial_number=self.serial_number,
                    timeout=self.timeout_s,
                )
                raise TimeoutError("ESP32 command response timeout") from e
            stop_time_ns = time.perf_counter_ns()
            response["esp32_response_time"] = (stop_time_ns - start_time_ns) / 1e9
            logger.debug(
                "esp32_receive_response",
                device_serial_number=self.serial_number,
                response=response,
            )
            success = response.get("success")
            if assert_success and not success:
                raise Exception(
                    f"Command {command} to {self.serial_number} failed, {response}"
                )

            return response
