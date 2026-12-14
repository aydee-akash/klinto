"""Shuffled live runs: a random, valid problem each time, its answer kept out of the scenario."""

from evals.catalog import CAUSE_WORDS, shuffled


def test_shuffled_is_repeatable_per_seed():
    a, b = shuffled(7), shuffled(7)
    assert a[0].model_dump() == b[0].model_dump() and a[1] == b[1]


def test_shuffled_covers_many_causes_and_hides_them():
    seen = set()
    for seed in range(200):
        sc, answer = shuffled(seed)
        assert sc.name == "shuffle" and "hidden" in sc.description
        assert answer.startswith("It was: ")
        for inj in sc.injections:
            assert inj.cause not in sc.description
            seen.add((inj.cause, inj.variant))
        assert len(sc.injections) in (1, 2)
    assert seen == set(CAUSE_WORDS)  # every cause variant turns up


def test_some_shuffles_land_on_minuto_and_say_so():
    on_minuto = 0
    for seed in range(300):
        sc, answer = shuffled(seed)
        hit = [i for i in sc.injections if i.platform == "minuto"]
        if hit:
            on_minuto += 1
            assert sc.platforms == ["swiftcart", "minuto"]
            assert "on Minuto" in answer
            assert all(i.stores == "all" or all(s.startswith("MN-") for s in i.stores) for i in hit)
        else:
            assert "Minuto" not in answer
    assert 40 < on_minuto < 120  # about a quarter of all shuffles
