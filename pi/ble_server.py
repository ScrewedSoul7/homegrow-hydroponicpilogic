from __future__ import annotations

import asyncio
import logging
import time

import ble_protocol as bp
import db
from config import (
    BLE_CONTROL_UUID,
    BLE_DATA_UUID,
    BLE_MAX_ROWS,
    BLE_NOTIFY_GAP_S,
    BLE_SERVICE_UUID,
    DEVICE_NAME,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("ble")


def read_snapshots(wanted: int) -> list[str]:
    conn = db.connect_readonly()
    try:
        rows = db.get_recent_readings(conn, wanted)
    finally:
        conn.close()
    return bp.build_messages(rows, wanted, time.time())


class HydroBLEServer:
    def __init__(self):
        self._server = None
        self._busy = False
        self._loop = None

    async def start(self):
        from bless import BlessServer, GATTAttributePermissions, GATTCharacteristicProperties

        self._loop = asyncio.get_running_loop()
        name = DEVICE_NAME
        self._server = BlessServer(name=name)
        self._server.read_request_func = self._on_read
        self._server.write_request_func = self._on_write

        await self._server.add_new_service(BLE_SERVICE_UUID)
        await self._server.add_new_characteristic(
            BLE_SERVICE_UUID,
            BLE_CONTROL_UUID,
            GATTCharacteristicProperties.write | GATTCharacteristicProperties.write_without_response,
            None,
            GATTAttributePermissions.writeable,
        )
        await self._server.add_new_characteristic(
            BLE_SERVICE_UUID,
            BLE_DATA_UUID,
            GATTCharacteristicProperties.notify | GATTCharacteristicProperties.read,
            None,
            GATTAttributePermissions.readable,
        )

        await self._server.start()
        log.info("advertising as %s, service %s", name, BLE_SERVICE_UUID)

    def _on_read(self, characteristic, **kwargs) -> bytes:
        log.info("read on %s", characteristic.uuid)
        return characteristic.value or b""

    def _on_write(self, characteristic, value, **kwargs):
        log.info("write on %s: %r", characteristic.uuid, bytes(value))

        if characteristic.uuid.lower() != BLE_CONTROL_UUID.lower():
            return

        wanted = bp.parse_request(bytes(value))
        if wanted is None:
            self._notify(bp.error_message("bad request"))
            return

        if self._busy:
            return

        asyncio.run_coroutine_threadsafe(self._serve(min(wanted, BLE_MAX_ROWS)), self._loop)

    def _notify(self, message: str):
        self._server.get_characteristic(BLE_DATA_UUID).value = message.encode()
        self._server.update_value(BLE_SERVICE_UUID, BLE_DATA_UUID)

    async def _serve(self, wanted: int):
        self._busy = True
        try:
            try:
                messages = await asyncio.to_thread(read_snapshots, wanted)
            except Exception as exc:
                log.error("database read failed: %s", exc)
                self._notify(bp.error_message("db busy"))
                return

            if bp.oversized(messages):
                self._notify(bp.error_message("row too large"))
                return

            for message in messages:
                self._notify(message)
                await asyncio.sleep(BLE_NOTIFY_GAP_S)
            log.info("sent %d snapshot(s)", len(messages) - 2)
        finally:
            self._busy = False


async def main():
    server = HydroBLEServer()
    await server.start()
    await asyncio.Event().wait()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
