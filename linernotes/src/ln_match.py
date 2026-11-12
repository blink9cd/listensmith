"""Ruling L6: decide which MusicBrainz artist is the listener's, by name and by albums.

A candidate is considered when its name or an alias has the seed's artist key, or, for a
name that is not blank or only a qualifier, when `cover_art`'s `normalize` reads the two
alike (so "&" still meets "and", and a symbol-only name meets only its own text); every
name is bounded first, because the network chooses the candidates' names and `normalize`
is quadratic in length. It is then judged by
`cover_art`'s `pick_album` against the listener's album titles, so the qualifier veto
("Harbor Lights (Teal)" is not "Harbor Lights (Gold)") has one source. Exactly one
candidate with a matched album is sure; anything else goes to review.

Entry point assumptions: imported only; `FetchFailed` propagates to the caller.
"""

from __future__ import annotations

from collections.abc import Sequence

import ln_libs  # noqa: F401 - puts cover_art on sys.path
import cover_art  # noqa: F401 - its import puts artwork_match on sys.path
from artwork_match import normalize, pick_album
from ln_names import artist_key, bounded
from ln_http import Fetcher
from ln_musicbrainz import release_groups, search_artists
from ln_types import ArtistSeed, Candidate, MatchResult, ReleaseGroup, Verdict


def _shape(group: ReleaseGroup, artist: str) -> dict[str, object]:
    """`group` as the iTunes-style candidate dict `pick_album` reads."""
    date = f"{group.year}-01-01" if group.year else None
    return {"collectionName": group.title, "artistName": artist, "releaseDate": date}


def album_matches(
    seed: ArtistSeed, candidate: Candidate, groups: Sequence[ReleaseGroup]
) -> tuple[str, ...]:
    """The listener's titles that `pick_album` finds among the candidate's `groups`, sorted."""
    pool = [_shape(group, seed.name) for group in groups]
    return tuple(
        sorted(
            title
            for title in seed.albums
            if pick_album(pool, artist=seed.name, album=title, year=None, tracks=None)
        )
    )


def _names_seed(seed: ArtistSeed, candidate: Candidate) -> bool:
    """Whether the candidate's name or an alias is the seed's name."""
    key, loose = artist_key(seed.name), normalize(bounded(seed.name))
    # `loose` is empty only for a blank or qualifier-only name such as "(Live)", which
    # the `loose and` guard skips. A symbol-only name is compared by its own text.
    return any(
        artist_key(n) == key or (loose and normalize(bounded(n)) == loose)
        for n in (candidate.name, *candidate.aliases)
    )


def decide(seed: ArtistSeed, fetch: Fetcher) -> MatchResult:
    """Search MusicBrainz for `seed` and decide per L6: sure only with one album-backed hit."""
    verdicts = tuple(
        Verdict(c, album_matches(seed, c, release_groups(fetch, c.mbid)))
        for c in search_artists(fetch, seed.name)
        if _names_seed(seed, c)
    )
    backed = [v for v in verdicts if v.matched_albums]
    if len(backed) == 1:
        return MatchResult("sure", backed[0].candidate.mbid, verdicts)
    return MatchResult("review", None, verdicts)
