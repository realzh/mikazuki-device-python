import asyncio
from device_python import log

logger = log.get_logger("program")


from device_python import connect

logger.info("start")
asyncio.run(connect.connect_to_server())
