import Live
from typing import Any, Tuple, List, Optional
from .handler import AbletonOSCHandler


# Live 12.4 top-level browser categories, verified by /live/browser/probe.
# `user_folders` is excluded from name-lookup categories because it is a
# BrowserItemVector (not a BrowserItem), and is handled specially in
# _category_roots(). All others are BrowserItem subtrees with `.children`.
BROWSER_CATEGORIES = (
    "instruments", "audio_effects", "midi_effects", "sounds",
    "drums", "samples", "max_for_live", "plugins", "packs",
    "user_library", "user_folders", "current_project",
    "legacy_libraries", "clips", "colors",
)

# File-extension suffixes Live strips for display name vs filename.
# Normalizing these lets a caller pass either "In The Shell" or "In The Shell.adg".
_PRESET_EXTS = (".adg", ".adv", ".alc", ".ams", ".adp", ".amxd", ".aupreset")


def _norm_name(s: str) -> str:
    s = (s or "").strip().lower()
    for ext in _PRESET_EXTS:
        if s.endswith(ext):
            return s[: -len(ext)]
    return s


def _is_uri(s: str) -> bool:
    return s.startswith("query:") or "://" in s


def _category_roots(browser, category: str) -> List[Any]:
    """Return the list of BrowserItem subtrees to search for a category.
    user_folders is a Vector of BrowserItems (each a user-mounted folder);
    every other category is a single BrowserItem with .children."""
    if category == "user_folders":
        try:
            return list(getattr(browser, "user_folders", []))
        except Exception:
            return []
    root = getattr(browser, category, None)
    return [root] if root is not None else []


def _find_item(root, target_name: Optional[str] = None,
               target_uri: Optional[str] = None,
               max_depth: int = 8, max_visits: int = 20000):
    """Depth-limited search for a loadable BrowserItem under `root`.

    URI match (exact) wins if both are provided. Name match is
    case-insensitive and normalized to ignore preset extensions
    (.adg, .adv, .alc, .ams, .adp, .amxd, .aupreset)."""
    if target_name is None and target_uri is None:
        return None
    norm_target = _norm_name(target_name) if target_name else None
    visits = [0]

    def walk(item, depth):
        if depth > max_depth or visits[0] > max_visits:
            return None
        visits[0] += 1
        try:
            if target_uri is not None:
                u = getattr(item, "uri", None)
                if u and u == target_uri and getattr(item, "is_loadable", False):
                    return item
            if norm_target is not None:
                n = getattr(item, "name", None)
                if n and _norm_name(n) == norm_target and getattr(item, "is_loadable", False):
                    return item
            children = getattr(item, "children", None)
            if children:
                for ch in children:
                    rv = walk(ch, depth + 1)
                    if rv is not None:
                        return rv
        except Exception:
            pass
        return None

    return walk(root, 0)


class BrowserHandler(AbletonOSCHandler):
    def __init__(self, manager):
        super().__init__(manager)
        self.class_identifier = "browser"

    def init_api(self):
        # ─── /live/browser/load_device ────────────────────────────────────
        # Load a device (or saved rack) from the browser onto a track's
        # device chain, end-of-chain insertion.
        #   args: [track_index:int, category:str, name_or_uri:str]
        # category is one of BROWSER_CATEGORIES. name_or_uri may be a
        # display name (case-insensitive, .adg-extension optional) or an
        # exact `query:...`/`...://...` uri.
        def load_device(params: Tuple[Any]) -> None:
            try:
                track_index = int(params[0])
                category = str(params[1])
                lookup = str(params[2])
            except (IndexError, ValueError, TypeError) as e:
                msg = "load_device: bad args %s (%s)" % (str(params), e)
                self.logger.error(msg)
                self.osc_server.send("/live/error", (msg,))
                return

            song = self.song
            if track_index < 0 or track_index >= len(song.tracks):
                msg = "load_device: track_index %d out of range (have %d)" % (
                    track_index, len(song.tracks))
                self.logger.error(msg)
                self.osc_server.send("/live/error", (msg,))
                return

            if category not in BROWSER_CATEGORIES:
                msg = "load_device: unknown category %r (valid: %s)" % (
                    category, ", ".join(BROWSER_CATEGORIES))
                self.logger.error(msg)
                self.osc_server.send("/live/error", (msg,))
                return

            app = Live.Application.get_application()
            roots = _category_roots(app.browser, category)
            target_uri = lookup if _is_uri(lookup) else None
            target_name = None if target_uri else lookup

            item = None
            for root in roots:
                item = _find_item(root, target_name=target_name, target_uri=target_uri)
                if item is not None:
                    break

            if item is None:
                msg = "load_device: %r not found in browser.%s" % (lookup, category)
                self.logger.error(msg)
                self.osc_server.send("/live/error", (msg,))
                return

            try:
                song.view.selected_track = song.tracks[track_index]
            except Exception as e:
                self.logger.error("load_device: select_track failed: %s" % e)
                # not fatal — load_item may still target last-selected

            try:
                app.browser.load_item(item)
                self.logger.info("load_device: %r (uri=%s) -> track %d" % (
                    getattr(item, "name", "?"), getattr(item, "uri", "?"), track_index))
            except Exception as e:
                msg = "load_device: load_item raised: %s" % e
                self.logger.error(msg)
                self.osc_server.send("/live/error", (msg,))
                return

        self.osc_server.add_handler("/live/browser/load_device", load_device)

        # ─── /live/browser/preview ────────────────────────────────────────
        #   args: [category:str, name_or_uri:str]
        def preview(params: Tuple[Any]) -> None:
            try:
                category = str(params[0])
                lookup = str(params[1])
            except (IndexError, ValueError, TypeError):
                self.osc_server.send("/live/error", ("preview: bad args",))
                return
            if category not in BROWSER_CATEGORIES:
                self.osc_server.send("/live/error",
                                     ("preview: unknown category %r" % category,))
                return
            app = Live.Application.get_application()
            roots = _category_roots(app.browser, category)
            target_uri = lookup if _is_uri(lookup) else None
            target_name = None if target_uri else lookup
            item = None
            for root in roots:
                item = _find_item(root, target_name=target_name, target_uri=target_uri)
                if item is not None:
                    break
            if item is None:
                self.osc_server.send("/live/error",
                                     ("preview: %r not found in browser.%s" % (lookup, category),))
                return
            try:
                app.browser.preview_item(item)
                self.logger.info("preview: %r" % getattr(item, "name", "?"))
            except Exception as e:
                self.osc_server.send("/live/error", ("preview: failed: %s" % e,))

        self.osc_server.add_handler("/live/browser/preview", preview)

        # ─── /live/browser/stop_preview ──────────────────────────────────
        def stop_preview(_params) -> None:
            try:
                Live.Application.get_application().browser.stop_preview()
                self.logger.info("stop_preview")
            except Exception as e:
                self.osc_server.send("/live/error", ("stop_preview: failed: %s" % e,))

        self.osc_server.add_handler("/live/browser/stop_preview", stop_preview)

        # ─── /live/browser/probe (promoted from temporary diagnostic) ─────
        # Read-only introspection: dumps the browser surface, a sample of
        # categories, an Operator-find result, RackDevice macro-mapping
        # surface, and .adg visibility — to logs/abletonosc.log.
        # Fire-and-forget; not part of normal control flow. Useful when
        # the LOM surface needs re-verification across Live versions.
        def probe(_params):
            log = self.logger

            def sdir(o):
                try:
                    return [n for n in dir(o) if not n.startswith("__")]
                except Exception as e:
                    return ["<dir-error: %s>" % e]

            def sattr(o, n):
                try:
                    return getattr(o, n)
                except Exception as e:
                    return "<attr-error: %s>" % e

            log.info("============ BROWSER PROBE START ============")
            app = Live.Application.get_application()

            # ─── A. Browser tree ───────────────────────────────────────
            log.info("[PROBE A] BROWSER TREE")
            browser = sattr(app, "browser")
            log.info("[PROBE A]   type(app.browser) = %s" % type(browser).__name__)
            log.info("[PROBE A]   dir(app.browser) = %s" % sdir(browser))
            has_load = hasattr(browser, "load_item")
            log.info("[PROBE A]   hasattr(browser, 'load_item') = %s" % has_load)
            for cand in ("filter_type", "hotswap_target", "preview_item", "stop_preview"):
                log.info("[PROBE A]   browser.%s present=%s" % (cand, hasattr(browser, cand)))

            for cat in BROWSER_CATEGORIES:
                roots = _category_roots(browser, cat)
                if not roots:
                    log.info("[PROBE A]   browser.%s: <absent>" % cat)
                    continue
                for ri, root in enumerate(roots):
                    try:
                        n_children = len(list(root.children)) if hasattr(root, "children") else 0
                        log.info("[PROBE A]   browser.%s[%d]: name=%r children=%d "
                                 "is_loadable=%s is_folder=%s" %
                                 (cat, ri, sattr(root, "name"), n_children,
                                  sattr(root, "is_loadable"), sattr(root, "is_folder")))
                    except Exception as e:
                        log.info("[PROBE A]   browser.%s[%d]: <error: %s>" % (cat, ri, e))

            # Operator find
            op = _find_item(getattr(browser, "instruments", None), target_name="Operator")
            if op is not None:
                log.info("[PROBE A]   FOUND Operator: is_loadable=%s uri=%s" % (
                    sattr(op, "is_loadable"), sattr(op, "uri")))
                log.info("[PROBE A]   dir(Operator item) = %s" % sdir(op))
            else:
                log.info("[PROBE A]   Operator NOT FOUND")

            # ─── B. Macro mapping (GAP-02 verdict) ─────────────────────
            log.info("[PROBE B] MACRO MAPPING INTROSPECTION")
            song = app.get_document()
            found = None
            for ti, track in enumerate(song.tracks):
                try:
                    for di, dev in enumerate(track.devices):
                        cn = str(sattr(dev, "class_name") or "")
                        if "Rack" in cn or "GroupDevice" in cn:
                            found = (dev, ti, di, cn)
                            break
                    if found:
                        break
                except Exception:
                    pass
            if not found:
                log.info("[PROBE B]   No RackDevice in current set.")
            else:
                rack, ti, di, cn = found
                log.info("[PROBE B]   Rack track=%d device=%d class=%s name=%r" % (
                    ti, di, cn, sattr(rack, "name")))
                attrs = sdir(rack)
                kw = ("macro", "map", "param", "variation", "assign",
                      "learn", "configure", "chain")
                interesting = [a for a in attrs if any(k in a.lower() for k in kw)]
                log.info("[PROBE B]   rack interesting attrs: %s" % interesting)
                mapping_verbs = [a for a in attrs
                                 if any(k in a.lower()
                                        for k in ("map_to", "_map_to", "assign", "learn_macro"))]
                log.info("[PROBE B]   rack mapping-CREATION verbs: %s "
                         "(empty list = GAP-02 confirmed permanent-manual)" % mapping_verbs)

            # ─── C. .adg visibility ────────────────────────────────────
            log.info("[PROBE C] .adg LOADABILITY")
            adg_hits = []
            visits = [0]

            def scan(item, depth=0, max_depth=6, cap=10, vcap=8000):
                if depth > max_depth or len(adg_hits) >= cap or visits[0] > vcap:
                    return
                visits[0] += 1
                try:
                    name = str(sattr(item, "name") or "")
                    uri = str(sattr(item, "uri") or "")
                    if ".adg" in name.lower() or ".adg" in uri.lower():
                        adg_hits.append({
                            "name": name, "uri": uri[:140],
                            "is_loadable": sattr(item, "is_loadable"),
                            "depth": depth,
                        })
                    ch = getattr(item, "children", None)
                    if ch:
                        for c in ch:
                            scan(c, depth + 1, max_depth, cap, vcap)
                except Exception:
                    pass

            for cat in ("user_library", "instruments", "current_project"):
                for root in _category_roots(browser, cat):
                    scan(root)
                    if len(adg_hits) >= 10:
                        break
            log.info("[PROBE C]   .adg hits (capped 10): %d" % len(adg_hits))
            for h in adg_hits:
                log.info("[PROBE C]     %s" % h)

            log.info("============ BROWSER PROBE END ============")

        self.osc_server.add_handler("/live/browser/probe", probe)
