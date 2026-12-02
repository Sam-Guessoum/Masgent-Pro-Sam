"""Search every crystal catalog at once and merge records of the same material.

Two records are duplicates when they share a reduced formula and a space group
and pymatgen's StructureMatcher maps one cell onto the other at a similar
volume. Magnetic order is not compared. Every source record is kept on the
merged entry.
"""
from collections import OrderedDict, defaultdict
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from time import monotonic

# Earlier sources supply the structure shown for a merged entry.
SOURCE_PRIORITY = ("mp", "alexandria", "oqmd", "aflow", "nomad", "bundled")
MAX_COMPARED_SITES = 200
VOLUME_TOLERANCE = 0.10
SYMMETRY_TOLERANCE = 0.1


class SourceError(Exception):
    """A catalog failed; the message is shown to the user."""


class Skipped(Exception):
    """A catalog does not apply to this search; the message says why."""


def make_record(source, entry, formula, structure=None, **extra):
    """Describe one catalog record. Records that cannot be compared have no cell."""
    record = dict(source=source, id=entry, formula=formula or entry, spacegroup=None, cell=None, **extra)
    record.update(formula_size(structure.composition if structure is not None else formula))
    if structure is None:
        return record
    if len(structure) > MAX_COMPARED_SITES:
        return record
    try:
        record.update(comparison_cell(structure))
    except Exception:  # symmetry and cell reduction reject malformed provider geometry in many ways
        pass
    return record


def formula_size(composition):
    """Count elements and atoms in the reduced formula, which order results from simplest to most complex."""
    from pymatgen.core import Composition

    try:
        reduced = Composition(composition).element_composition.reduced_composition
        return dict(formula=reduced.reduced_formula, nelements=len(reduced.elements), atoms=reduced.num_atoms)
    except (ValueError, TypeError, KeyError):
        return dict(nelements=99, atoms=float("inf"))


def comparison_cell(structure):
    from pymatgen.core import Structure
    from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

    # Drop oxidation states and magnetic moments, which only some sources supply.
    plain = Structure(structure.lattice, [site.species.element_composition for site in structure],
                      structure.frac_coords)
    analyzer = SpacegroupAnalyzer(plain, symprec=SYMMETRY_TOLERANCE)
    cell = plain.get_primitive_structure().get_reduced_structure()
    return dict(spacegroup=analyzer.get_space_group_symbol(), number=analyzer.get_space_group_number(),
                volume=cell.volume / len(cell), cell=cell)


def merge_records(records):
    """Group duplicate records; the first record of each group represents it."""
    from pymatgen.analysis.structure_matcher import StructureMatcher

    matcher = StructureMatcher(primitive_cell=False, scale=False)
    rank = {source: index for index, source in enumerate(SOURCE_PRIORITY)}
    groups, buckets, seen = [], defaultdict(list), set()
    for record in sorted(records, key=lambda item: rank[item["source"]]):
        if (record["source"], record["id"]) in seen:
            continue
        seen.add((record["source"], record["id"]))
        if record["cell"] is None:
            groups.append([record])
            continue
        bucket = buckets[record["formula"], record["number"], len(record["cell"])]
        for group in bucket:
            first = group[0]
            if (abs(record["volume"] / first["volume"] - 1) <= VOLUME_TOLERANCE
                    and matcher.fit(first["cell"], record["cell"])):
                group.append(record)
                break
        else:
            group = [record]
            bucket.append(group)
            groups.append(group)
    # Closest matches first: fewest elements, then the simplest formula, then crystals most sources agree on.
    groups.sort(key=lambda group: (group[0]["nelements"], group[0]["atoms"], group[0]["formula"],
                                   -len({item["source"] for item in group}), -len(group)))
    return groups


def describe_group(group):
    first = group[0]
    return dict(formula=first["formula"], spacegroup=first["spacegroup"], compared=first["cell"] is not None,
                records=[{key: record[key] for key in ("source", "id", "index") if key in record}
                         for record in group])


class SourceState:
    def __init__(self):
        self.records, self.pages, self.cursor = [], 0, ""
        self.more, self.pending, self.skipped = True, False, False
        self.message = ""


class CombinedSearch:
    """Run catalog searches in the background so slow sources never hold up fast ones.

    ``fetchers`` maps each source to ``fetch(query, symbols, cursor)``, which returns
    ``(records, next cursor)``. The first cursor is empty, as is the one after the last page.
    """

    MAX_PAGES = 5
    LIFETIME = 600
    MAX_SEARCHES = 16

    def __init__(self, fetchers):
        self.fetchers = fetchers
        self.pool = ThreadPoolExecutor(max_workers=12, thread_name_prefix="catalog")
        self.lock = Lock()
        self.searches = OrderedDict()

    def poll(self, query, symbols, pages=1, retry=False):
        """Start any missing work and return everything that has arrived so far."""
        key = (query, tuple(sorted(set(symbols))))
        now = monotonic()
        with self.lock:
            for old in [item for item, search in self.searches.items() if now - search["used"] > self.LIFETIME]:
                del self.searches[old]
            search = self.searches.get(key)
            if search is None:
                search = dict(lock=Lock(), merge_lock=Lock(), version=0, merged=(-1, []),
                              sources={source: SourceState() for source in self.fetchers})
                self.searches[key] = search
            search["used"] = now
            self.searches.move_to_end(key)
            while len(self.searches) > self.MAX_SEARCHES:
                self.searches.popitem(last=False)
        with search["lock"]:
            for source, state in search["sources"].items():
                if state.pending or state.skipped or not state.more or state.pages >= min(pages, self.MAX_PAGES):
                    continue
                if state.message and not retry:
                    continue
                state.message, state.pending = "", True
                self.pool.submit(self._fetch, search, source, key)
        return self._response(search)

    def _fetch(self, search, source, key):
        state = search["sources"][source]
        records, cursor, message, skipped = [], "", "", False
        try:
            records, cursor = self.fetchers[source](key[0], list(key[1]), state.cursor)
        except Skipped as reason:
            message, skipped = str(reason), True
        except SourceError as reason:
            message = str(reason)
        except Exception:
            message = "This catalog returned an unreadable response."
        with search["lock"]:
            state.pending, state.message, state.skipped = False, message, skipped
            if not message:
                state.records.extend(records)
                state.pages += 1
                state.cursor, state.more = cursor, bool(cursor)
            search["version"] += 1

    def _response(self, search):
        with search["merge_lock"]:
            with search["lock"]:
                version = search["version"]
                records = [record for state in search["sources"].values() for record in state.records]
                sources = [dict(id=source, count=len(state.records), message=state.message,
                                skipped=state.skipped, pending=state.pending,
                                more=state.more and not state.skipped and not state.message,
                                full=state.pages >= self.MAX_PAGES)
                           for source, state in search["sources"].items()]
            if search["merged"][0] != version:
                search["merged"] = (version, [describe_group(group) for group in merge_records(records)])
            items = search["merged"][1]
        return {"items": items, "records": sum(len(item["records"]) for item in items), "sources": sources,
                "pending": any(source["pending"] for source in sources)}
