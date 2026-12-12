"""The simulator remembers its pretend radar and phone switches across a restart."""
import asyncio

from keplesafe.__main__ import build


def test_the_simulator_remembers_its_switches(cfg, clock):
    first = build(cfg, clock=clock)
    first.sim.radars["radar-01"].sending = True
    first.sim.radars["radar-01"].moving = True
    first.sim.phones["phone-01"].want_connected = True
    first.sim.save_switches()
    first.hub.conn.close()

    again = build(cfg, clock=clock)

    async def restart():
        restored = again.sim.restore_switches()
        radar, phone = again.sim.radars["radar-01"], again.sim.phones["phone-01"]
        state = (radar.sending, radar.moving, phone.want_connected)
        await again.sim.close()  # stops the pretend radar and phone before they send anything
        return restored, state

    restored, state = asyncio.run(restart())
    assert state == (True, True, True)
    assert restored == ["the pretend radar radar-01 sends activity again", "the pretend phone phone-01 listens again"]
    again.hub.conn.close()


def test_nothing_is_restored_on_a_first_start(app):
    assert app.sim.restore_switches() == []
