from play.system_stats import SystemStats, Sample


def test_sample_reads_ram_and_cpu_load():
    stats = SystemStats()
    first = stats.sample()
    assert isinstance(first, Sample)
    assert first.cpu_load is None  # Load needs two samples
    second = stats.sample()
    assert second.ram_total and 0 < second.ram_used <= second.ram_total
    assert second.cpu_load is None or 0 <= second.cpu_load <= 100
