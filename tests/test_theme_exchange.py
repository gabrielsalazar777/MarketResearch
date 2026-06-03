from research_memory.theme_exchange import (
    diff_theme_packs,
    empty_theme_pack,
    merge_pack,
)


def pack(themes=None, memberships=None):
    payload = empty_theme_pack()
    payload["themes"] = themes or []
    payload["memberships"] = memberships or []
    return payload


def test_diff_flags_canonical_rejected_membership_conflict():
    current = pack(
        memberships=[
            {
                "theme": "Space Economy And Launch",
                "ticker": "RKLB",
                "status": "canonical",
                "updated_by": "Gabe",
            }
        ]
    )
    incoming = pack(
        memberships=[
            {
                "theme": "Space Economy And Launch",
                "ticker": "RKLB",
                "status": "rejected",
                "updated_by": "Gabe",
            }
        ]
    )

    delta = diff_theme_packs(incoming, current)

    assert not delta.has_changes()
    assert len(delta.membership_conflicts) == 1
    assert delta.membership_conflicts[0].reason == "canonical_rejected_status_conflict"


def test_diff_skips_proposed_when_current_membership_is_rejected():
    current = pack(
        memberships=[
            {
                "theme": "AI Accelerators And Memory",
                "ticker": "TSLA",
                "status": "rejected",
                "updated_by": "Gabe",
            }
        ]
    )
    incoming = pack(
        memberships=[
            {
                "theme": "AI Accelerators And Memory",
                "ticker": "TSLA",
                "status": "proposed",
                "updated_by": "system",
            }
        ]
    )

    delta = diff_theme_packs(incoming, current)

    assert not delta.has_changes()
    assert not delta.has_conflicts()
    assert len(delta.memberships_skipped) == 1


def test_merge_pack_preserves_existing_entries_and_adds_local_entries():
    shared = pack(
        themes=[
            {
                "name": "Space Economy And Launch",
                "status": "canonical",
                "updated_by": "Gabe",
            }
        ],
        memberships=[
            {
                "theme": "Space Economy And Launch",
                "ticker": "RKLB",
                "status": "canonical",
                "updated_by": "Gabe",
            }
        ],
    )
    local = pack(
        themes=[
            {
                "name": "AI Buildout - Optical Networking",
                "status": "proposed",
                "updated_by": "Gabe",
            }
        ],
        memberships=[
            {
                "theme": "AI Buildout - Optical Networking",
                "ticker": "COHR",
                "status": "proposed",
                "updated_by": "Gabe",
            }
        ],
    )

    delta = diff_theme_packs(local, shared)
    merged = merge_pack(shared, local, delta, exported_by="Gabe")

    theme_names = {theme["name"] for theme in merged["themes"]}
    membership_keys = {(item["theme"], item["ticker"]) for item in merged["memberships"]}
    assert theme_names == {"Space Economy And Launch", "AI Buildout - Optical Networking"}
    assert membership_keys == {
        ("Space Economy And Launch", "RKLB"),
        ("AI Buildout - Optical Networking", "COHR"),
    }
