import asyncio

import pytest

from storage_contract import SerializedStore, exercise_store, portable


class InjectedFailure(Exception):
    pass


def test_serialized_store_obeys_contract():
    async def check(writer_type):
        writer = writer_type()
        reader = SerializedStore(writer.shared)

        async def fail(record, expected_revision, events):
            staged = asyncio.Event()
            release = asyncio.Event()

            async def block(new, prepared):
                staged.set()
                await release.wait()
                raise InjectedFailure

            writer.before_publish = block
            pending = asyncio.create_task(writer.commit(record, expected_revision, events))
            await asyncio.wait_for(staged.wait(), timeout=1)
            try:
                assert (await reader.read(record.id)).revision == expected_revision
                history = await reader.read_events(record.id, after=None, through=record.revision, limit=20)
                assert all(item["revision"] <= expected_revision for item in history)
            finally:
                release.set()
                with pytest.raises(InjectedFailure):
                    await pending
                del writer.before_publish

        await exercise_store(writer, reader, fail)

    asyncio.run(check(SerializedStore))

    class PartialPublication(SerializedStore):
        async def _write(self, record, events):
            self.shared.records[record.id] = portable(record)
            await super()._write(record, events)

    with pytest.raises(AssertionError):
        asyncio.run(check(PartialPublication))
