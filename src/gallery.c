/* gallery.c — interactive shape library browser + playground with intents */
#include "gallery.h"
#include "gen.h"
#include "raster.h"
#include "screen.h"
#include "term.h"
#include "world.h"
#include "noise.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const rgb_t UI_FG = {170, 186, 180};
static const rgb_t UI_DIM = {90, 104, 100};
static const rgb_t UI_HI = {240, 210, 120};
static const rgb_t UI_BG = {10, 14, 16};

/* ================================================================== */
/* gallery                                                             */
/* ================================================================== */

typedef struct {
    int idx, clip, scale, flip, depth, paused, occl, props, moving, bg;
    float t, mx;
    int step;
    uint64_t seed;
} gstate_t;

static void draw_occluders(raster_t *r, int cx, int gy, int z, float t)
{
    /* grass blades in front of and behind the shape: shows how per-pixel depth works */
    for (int i = -30; i <= 30; i += 3) {
        int x0 = cx + i;
        int h = 6 + (int)(hash2f(i, 3, 9u) * 14.0f);
        int zz = z + ((i / 3) % 3 == 0 ? 4 : (i / 3) % 3 == 1 ? -4 : 1);
        rgb_t c = zz > z ? mkrgb(70, 120, 76) : zz < z ? mkrgb(30, 60, 44) : mkrgb(50, 90, 60);
        float sway = sinf(t * 1.3f + (float)i * 0.2f) * 2.0f;
        for (int k = 0; k < h; k++) {
            float u = (float)k / (float)h;
            raster_plot(r, x0 + (int)(sway * u * u), gy - k, c, zz);
        }
    }
}

static void gallery_draw(screen_t *sc, raster_t *r, library_t *lib, gstate_t *g)
{
    sprite_t *s = lib->items[g->idx];
    if (g->clip >= s->nclips) g->clip = 0;
    const clip_t *c = &s->clips[g->clip];
    int fi;
    if (g->paused) {
        fi = c->seq[((g->step % c->n) + c->n) % c->n];
    } else if (c->mode == CLIP_PARAM) {
        float v = sinf(g->t * 0.9f) * 0.8f + sinf(g->t * 2.3f) * 0.2f;
        fi = clip_frame_param(c, v);
    } else {
        fi = clip_frame_at(c, g->t);
    }
    const frame_t *f = &s->frames[fi];

    /* background */
    for (int y = 0; y < r->h; y++)
        for (int x = 0; x < r->w; x++) {
            rgb_t col = UI_BG;
            if (g->bg == 1) col = ((x / 4 + y / 4) & 1) ? mkrgb(22, 26, 28) : mkrgb(14, 18, 20);
            else if (g->bg == 2) col = mkrgb(70, 74, 78);
            r->c[y * r->w + x] = col;
            r->z[y * r->w + x] = Z_EMPTY;
        }
    int sc_ = g->scale;
    int cx = r->w / 2;
    /* vertically: anchor at the bottom -> stand on the "ground" at 82 %; anchor at the top (hanging) -> 10 % */
    int gy;
    if (f->ay < f->h / 3) gy = r->h / 10 + f->ay * sc_;
    else gy = NF_MIN(r->h - 3, (r->h - f->h * sc_) / 2 + f->ay * sc_);
    if (gy < 2) gy = 2;
    int x = cx;
    if (g->moving && c->speed > 0) {
        x = (int)fmodf(g->mx, (float)(r->w + 80)) - 40;
        if (g->flip) x = r->w - x;
    }
    /* ground line */
    for (int xx = 0; xx < r->w; xx++) raster_plot(r, xx, gy + 1, mkrgb(30, 36, 34), -1000);
    raster_blit(r, f, x, gy, 100, (g->flip ? BLIT_FLIPX : 0) | BLIT_NOFOG, sc_, NULL);
    if (g->occl) draw_occluders(r, x, gy, 100, g->t);
    if (g->depth) raster_depth_view(r, 92, 108);

    screen_from_raster(sc, r, 2);

    /* text */
    char line[512];
    screen_fill(sc, 0, 0, sc->w, 2, UI_BG);
    screen_fill(sc, 0, sc->h - 1, sc->w, 1, UI_BG);
    snprintf(line, sizeof line, " [%d/%d] %s", g->idx + 1, lib->n, s->name);
    int w = screen_text(sc, 0, 0, line, UI_HI, &UI_BG);
    snprintf(line, sizeof line, "  %s  tags: %s", s->src, s->tags);
    screen_text(sc, w, 0, line, UI_DIM, &UI_BG);
    static const char *modes[] = { "loop", "once", "pingpong", "param" };
    char spd[24] = "";
    if (c->speed > 0) snprintf(spd, sizeof spd, " %.0fpx/s", (double)c->speed);
    snprintf(line, sizeof line, " clip %d/%d: %s (%s %.0ffps%s)  frame %s [%d/%d] %dx%d  zoom %d%s%s%s",
             g->clip + 1, s->nclips, c->name, modes[c->mode], (double)c->fps, spd, f->name, fi + 1,
             s->nframes, f->w, f->h, g->scale, g->depth ? "  [DEPTH]" : "", g->occl ? "  [OCCLUSION]" : "",
             g->paused ? "  [PAUSED]" : "");
    if (s->gen) {
        char sd[40];
        snprintf(sd, sizeof sd, "  seed %llu", (unsigned long long)s->seed);
        strncat(line, sd, sizeof line - strlen(line) - 1);
    }
    screen_text(sc, 0, 1, line, UI_FG, &UI_BG);
    screen_text(sc, 0, sc->h - 1,
                " ←→ shape  ↑↓ clip  space pause  ,. frame  z zoom  f mirror  d depth  o occlusion"
                "  m motion  b background  s seed  p profile  r reload  q quit",
                UI_DIM, &UI_BG);
    if (g->props) {
        int y = 3;
        for (int i = 0; i < s->nprops && y < sc->h - 2; i++, y++) {
            snprintf(line, sizeof line, " %-12s %s ", s->props[i].key, s->props[i].val);
            screen_text(sc, 1, y, line, UI_FG, &UI_BG);
        }
        snprintf(line, sizeof line, " clips:");
        screen_text(sc, 1, y++, line, UI_DIM, &UI_BG);
        for (int i = 0; i < s->nclips && y < sc->h - 2; i++, y++) {
            snprintf(line, sizeof line, "  %s%s (%d) ", i == g->clip ? "▶" : " ", s->clips[i].name, s->clips[i].n);
            screen_text(sc, 1, y, line, i == g->clip ? UI_HI : UI_FG, &UI_BG);
        }
    }
    if (lib->nerrors) {
        snprintf(line, sizeof line, " parser errors: %d — last: %s", lib->nerrors, lib->errors[lib->nerrors - 1]);
        screen_text(sc, 0, sc->h - 2, line, mkrgb(230, 110, 90), &UI_BG);
    }
}

int gallery_run(library_t *lib, const char *assets_dir, uint64_t seed)
{
    if (term_init() != 0) {
        fprintf(stderr, "nightfall: an interactive terminal is required\n");
        return 1;
    }
    int cols, rows;
    term_size(&cols, &rows);
    screen_t sc;
    raster_t r;
    screen_init(&sc, cols, rows);
    raster_init(&r, cols, (rows - 3) * 2);

    gstate_t g;
    memset(&g, 0, sizeof g);
    g.scale = 2;
    g.seed = seed;
    /* start on the first creature, if there is one */
    for (int i = 0; i < lib->n; i++)
        if (sprite_has_tag(lib->items[i], "creature") && !lib->items[i]->gen) { g.idx = i; break; }

    double last = term_now();
    while (!term_quit_requested()) {
        if (term_resized()) {
            term_size(&cols, &rows);
            screen_resize(&sc, cols, rows);
            raster_resize(&r, cols, (rows - 3) * 2);
        }
        int k;
        while ((k = term_key()) != KEY_NONE) {
            sprite_t *s = lib->items[g.idx];
            switch (k) {
            case 'q': case KEY_ESC: goto done;
            case KEY_RIGHT: g.idx = (g.idx + 1) % lib->n; g.clip = 0; g.t = 0; g.step = 0; break;
            case KEY_LEFT: g.idx = (g.idx + lib->n - 1) % lib->n; g.clip = 0; g.t = 0; g.step = 0; break;
            case KEY_DOWN: g.clip = (g.clip + 1) % s->nclips; g.t = 0; g.step = 0; break;
            case KEY_UP: g.clip = (g.clip + s->nclips - 1) % s->nclips; g.t = 0; g.step = 0; break;
            case ' ': g.paused = !g.paused; g.step = 0; break;
            case '.': g.paused = 1; g.step++; break;
            case ',': g.paused = 1; g.step--; break;
            case 'z': g.scale = g.scale % 4 + 1; break;
            case 'f': g.flip = !g.flip; break;
            case 'd': g.depth = !g.depth; break;
            case 'o': g.occl = !g.occl; break;
            case 'm': g.moving = !g.moving; g.mx = 0; break;
            case 'b': g.bg = (g.bg + 1) % 3; break;
            case 'p': g.props = !g.props; break;
            case 's':
                if (s->gen) sprite_regen(s, s->seed * 6364136223846793005ull + 1442695040888963407ull);
                break;
            case 'r': {
                char name[NF_NAME];
                snprintf(name, sizeof name, "%s", s->name);
                lib_free(lib);
                nf_load_library(lib, assets_dir, g.seed);
                g.idx = 0;
                for (int i = 0; i < lib->n; i++)
                    if (strcmp(lib->items[i]->name, name) == 0) g.idx = i;
                g.clip = 0;
                break;
            }
            default: break;
            }
        }
        double now = term_now();
        float dt = (float)(now - last);
        last = now;
        if (!g.paused) {
            g.t += dt;
            const sprite_t *s = lib->items[g.idx];
            if (g.clip < s->nclips) g.mx += dt * s->clips[g.clip].speed * (float)g.scale;
        }
        gallery_draw(&sc, &r, lib, &g);
        screen_flush(&sc);
        term_sleep(1.0 / 20.0 - (term_now() - now));
    }
done:
    screen_free(&sc);
    raster_free(&r);
    term_restore();
    return 0;
}

/* ================================================================== */
/* playground                                                          */
/* ================================================================== */

typedef struct { const char *name; float weight; int max; } species_t;

static const species_t SPECIES[] = {
    { "rabbit", 10, 3 }, { "squirrel", 6, 2 }, { "hedgehog", 4, 1 }, { "mouse", 6, 2 },
    { "frog", 3, 2 }, { "snail", 2, 2 }, { "beetle", 3, 3 }, { "firefly", 12, 6 },
    { "moth", 4, 2 }, { "owl", 2, 1 }, { "bat", 1.5f, 1 }, { "fox", 1.5f, 1 },
    { "eyes", 4, 2 }, { "spirit", 0.8f, 1 }, { "deer", 0.7f, 1 },
    { "badger", 2, 1 }, { "boar", 0.7f, 1 }, { "wildcat", 0.8f, 1 }, { "weasel", 2, 1 },
    { "dormouse", 3, 2 }, { "mole", 2, 1 }, { "salamander", 2, 1 }, { "slug", 2, 2 },
    { "stag_beetle", 2, 1 }, { "dhole", 0.8f, 3 }, { "marten", 1.2f, 1 },
};

static int count_species(const world_t *w, const char *name)
{
    int n = 0;
    for (int i = 0; i < w->nact; i++)
        if (w->act[i].alive && strcmp(w->act[i].spr->name, name) == 0) n++;
    return n;
}

static int place_ok(const world_t *w, int i, int typemask, int free_only)
{
    return (typemask & (1 << w->place[i].type)) && (!free_only || w->place[i].occupant < 0);
}

static int random_place(world_t *w, int typemask, int free_only)
{
    int n = 0;
    for (int i = 0; i < w->nplace; i++) n += place_ok(w, i, typemask, free_only);
    if (!n) return -1;
    int k = rng_int(&w->rng, n);
    for (int i = 0; i < w->nplace; i++)
        if (place_ok(w, i, typemask, free_only) && k-- == 0) return i;
    return -1;
}

/* ------------------------------------------------------------------ */
/* biomes: recommendation lists (whitelists with weights) from "biome" blocks in assets/biomes/ */
/* ------------------------------------------------------------------ */

const char *g_event_arg = NULL;         /* --event NAME: start that event at the beginning (snap / record) */
const char *g_weather_arg = "auto";     /* auto | clear | mist | fog | drizzle | rain | rainfog (--weather) */
const char *g_biome_arg = "auto";       /* auto | off | NAME (command line, 'B' in the playground) */
static const sprite_t *g_biome;         /* biome of the current scene, NULL = no recommendations */
static float g_species_w[NF_COUNT(SPECIES)];

/* Weight of `name` in a list "a=3 b c=0.5" (no "=" means 1); -1 if it is not listed. */
static float list_weight(const char *list, const char *name)
{
    size_t nl = strlen(name);
    for (const char *s = list; *s;) {
        while (*s == ' ') s++;
        const char *e = s;
        while (*e && *e != ' ' && *e != '=') e++;
        float wgt = 1.0f;
        int hit = (size_t)(e - s) == nl && strncmp(s, name, nl) == 0;
        if (*e == '=') { wgt = (float)atof(e + 1); while (*e && *e != ' ') e++; }
        if (hit) return wgt;
        s = e;
    }
    return -1.0f;
}

/* Weighted pick from a list; only names that exist in the library. NULL if none. */
static const char *pick_list(const library_t *lib, rng_t *r, const char *list)
{
    const sprite_t *cand[48];
    float wt[48], total = 0;
    int n = 0;
    char buf[384];
    snprintf(buf, sizeof buf, "%s", list);
    for (char *tok = strtok(buf, " "); tok && n < 48; tok = strtok(NULL, " ")) {
        char *eq = strchr(tok, '=');
        float wgt = 1.0f;
        if (eq) { *eq = 0; wgt = (float)atof(eq + 1); }
        const sprite_t *s = lib_find(lib, tok);
        if (!s || wgt <= 0) continue;
        cand[n] = s; wt[n] = wgt; total += wgt; n++;
    }
    if (!n) return NULL;
    float u = rng_range(r, 0, total);
    for (int i = 0; i < n; i++) { u -= wt[i]; if (u <= 0) return cand[i]->name; }
    return cand[n - 1]->name;
}

/* A name from the biome's list `key`; without a biome (or list) uniformly from the defaults. */
static const char *bpick(const world_t *w, rng_t *r, const char *key, const char *const *def, int ndef)
{
    const char *v = g_biome ? sprite_prop(g_biome, key) : NULL;
    const char *n = v ? pick_list(w->lib, r, v) : NULL;
    return n ? n : def[rng_int(r, ndef)];
}

static float bnum(const char *key, float def)
{
    const char *v = g_biome ? sprite_prop(g_biome, key) : NULL;
    return v ? (float)atof(v) : def;
}

static const char *biome_label(void)
{
    if (!g_biome) return "no biome";
    const char *l = sprite_prop(g_biome, "label");
    return l ? l : g_biome->name;
}

static const sprite_t *choose_biome(const library_t *lib, rng_t *r)
{
    if (!strcmp(g_biome_arg, "off") || lib->nbiome == 0) return NULL;
    if (strcmp(g_biome_arg, "auto") != 0) {
        const sprite_t *b = lib_find_biome(lib, g_biome_arg);
        if (b) return b;
    }
    float total = 0;
    for (int i = 0; i < lib->nbiome; i++) {
        const char *v = sprite_prop(lib->biomes[i], "weight");
        total += v ? (float)atof(v) : 1.0f;
    }
    float u = rng_range(r, 0, total);
    for (int i = 0; i < lib->nbiome; i++) {
        const char *v = sprite_prop(lib->biomes[i], "weight");
        u -= v ? (float)atof(v) : 1.0f;
        if (u <= 0) return lib->biomes[i];
    }
    return lib->biomes[lib->nbiome - 1];
}

/* --spawn-rate NAME=F: replaces the species' spawn chance (the biome's chances add up to 1) */
#define MAX_RATE_OVR 16
static struct { char name[NF_NAME]; float f; } g_rate_ovr[MAX_RATE_OVR];
static int g_nrate_ovr;

int spawn_rate_set(const char *spec)
{
    const char *eq = strchr(spec, '=');
    if (!eq || eq == spec || g_nrate_ovr >= MAX_RATE_OVR || (size_t)(eq - spec) >= NF_NAME) return -1;
    memcpy(g_rate_ovr[g_nrate_ovr].name, spec, (size_t)(eq - spec));
    g_rate_ovr[g_nrate_ovr].name[eq - spec] = 0;
    g_rate_ovr[g_nrate_ovr].f = (float)atof(eq + 1);
    g_nrate_ovr++;
    return 0;
}

/* Applies the biome to the world: creature whitelist and floor patches. */
static void apply_biome(world_t *w, rng_t *r)
{
    const char *cl = g_biome ? sprite_prop(g_biome, "creatures") : NULL;
    for (size_t i = 0; i < NF_COUNT(SPECIES); i++) {
        float f = cl ? list_weight(cl, SPECIES[i].name) : 1.0f;
        g_species_w[i] = f < 0 ? 0 : f;
    }

    const char *gl = g_biome ? sprite_prop(g_biome, "ground") : NULL;
    int any = 0;
    for (int t = 0; t < GT_COUNT; t++) {
        float f = gl ? list_weight(gl, GROUND_NAMES[t]) : (rng_chance(r, 0.45f) ? rng_range(r, 0.3f, 1.0f) : 0.0f);
        w->ground_mix[t] = f < 0 ? 0 : f;
        any |= w->ground_mix[t] > 0;
    }
    if (!any) { w->ground_mix[GT_SOIL] = 1; w->ground_mix[GT_MOSS] = 0.6f; }
    w->ground_scale = bnum("ground_scale", 1.0f);
    /* weather: "weather fog=2 rain=0.6" = how much more / less likely than normal */
    const char *wl = g_biome ? sprite_prop(g_biome, "weather") : NULL;
    float fb = wl ? list_weight(wl, "fog") : 1.0f, rb = wl ? list_weight(wl, "rain") : 1.0f;
    w->wx.bias[WX_FOG] = fb < 0 ? 1.0f : fb;
    w->wx.bias[WX_RAIN] = rb < 0 ? 1.0f : rb;
    w->ground_seed = (uint32_t)rng_next(r);
}

int biome_cycle(const library_t *lib)
{
    /* auto -> each biome -> off -> auto */
    if (!strcmp(g_biome_arg, "auto")) g_biome_arg = lib->nbiome ? lib->biomes[0]->name : "off";
    else if (!strcmp(g_biome_arg, "off")) g_biome_arg = "auto";
    else {
        int i = 0;
        while (i < lib->nbiome && strcmp(lib->biomes[i]->name, g_biome_arg)) i++;
        g_biome_arg = i + 1 < lib->nbiome ? lib->biomes[i + 1]->name : "off";
    }
    return 0;
}

/* Director: decides who arrives, when and from where. */
static int spawn_species(world_t *w, const char *name)
{
    sprite_t *s = lib_find(w->lib, name);
    if (!s) return -1;
    profile_t p;
    profile_parse(s, &p);
    int left = rng_chance(&w->rng, 0.5f);
    float ex = left ? -18.0f : (float)w->w + 18.0f;
    int lane = actor_pick_lane(w, &p);    /* each species has its preferred row (profile "lane") */
    int i = -1;

    if ((p.navmask & NAV_HIDDEN) && !(p.navmask & NAV_GROUND)) {
        /* eyes: appear in a bush or in a hollow */
        int pl = random_place(w, (1 << PL_ENTRY) | (1 << PL_HOLLOW), 1);
        return pl >= 0 ? actor_spawn_hidden(w, name, pl) : -1;
    }
    if (p.burrow) {
        float x = rng_range(&w->rng, 20, (float)w->w - 20);
        return actor_spawn(w, name, x, world_ground(w, x), NAV_GROUND, lane);
    }
    if (p.navmask & NAV_AIR) {
        float y = rng_range(&w->rng, (float)w->h * 0.1f, (float)w->h * 0.6f);
        int z = w->ground_z + rng_between(&w->rng, 12, 26);   /* they fly in front of the trunks, not through them */
        /* the owl sometimes appears directly in a hollow (only the eyes glow) */
        if (sprite_clip_index(s, "in_hollow") >= 0 && rng_chance(&w->rng, 0.5f)) {
            for (int k = 0; k < w->nplace; k++) {
                place_t *pl = &w->place[k];
                if (pl->type != PL_HOLLOW || !pl->has_eye || pl->occupant >= 0) continue;
                i = actor_spawn(w, name, pl->ex, pl->ey, NAV_PERCH, z);
                if (i >= 0) actor_set_intent(w, &w->act[i], IN_ROOST);
                return i;
            }
        }
        i = actor_spawn(w, name, ex, y, NAV_AIR, z);
        return i;
    }
    /* ground creatures: from the edge, or they come out of a hideout */
    int homemask = p.homes & ((1 << PL_ENTRY) | (1 << PL_UNDER) | (1 << PL_SETT) | (p.navmask & NAV_CLIMB ? 1 << PL_HOLLOW : 0));
    if (homemask && rng_chance(&w->rng, 0.45f)) {
        int pl = random_place(w, homemask, 1);
        if (pl >= 0) {
            i = actor_spawn_hidden(w, name, pl);
            if (i >= 0) w->act[i].lane_z = lane;
            return i;
        }
    }
    i = actor_spawn(w, name, ex, world_ground(w, ex), NAV_GROUND, lane);
    /* pack (property "pack N"): the other members arrive right behind the leader */
    const char *pk = sprite_prop(s, "pack");
    if (i >= 0 && pk) {
        /* group size 1..N: a lone animal slightly more likely, the full N (if > 3) rare */
        int N = atoi(pk), size = 1;
        float wt[16], total = 0;
        for (int k = 1; k <= N && k < 16; k++) {
            wt[k] = k == 1 ? 1.2f : (k == N && N > 3) ? 0.15f : 1.0f;
            total += wt[k];
        }
        float u = rng_range(&w->rng, 0, total);
        for (int k = 1; k <= N && k < 16; k++) { u -= wt[k]; if (u <= 0) { size = k; break; } }
        int extra = size - 1;
        for (int k = 0; k < extra; k++) {
            float off = (left ? -1.0f : 1.0f) * rng_range(&w->rng, 10, 26) * (float)(k + 1);
            int j = actor_spawn(w, name, ex + off, world_ground(w, ex + off), NAV_GROUND, lane + rng_between(&w->rng, -3, 3));
            if (j < 0) break;
        }
    }
    return i;
}

/* --spawn-freq F: how often creatures arrive (1 = default, 2 = twice as often, 0 = none);
 * --max-creatures N: how many may be about at once (0 = automatic, by the width of the screen). */
float g_spawn_freq = 1.0f;
int g_max_creatures = 0;

static void director(world_t *w, float dt)
{
    if (g_spawn_freq <= 0.0f) return;
    w->next_spawn -= dt;
    if (w->next_spawn > 0) return;
    w->next_spawn = rng_range(&w->rng, 2.5f, 8.0f) / g_spawn_freq;
    int cap = g_max_creatures > 0 ? g_max_creatures : 5 + w->w / 40;
    if (w->population >= cap) return;
    /* Every species has a chance: 0 unless the biome lists it, the biome sets it (base weight × its
     * multiplier, normalised so that all biome chances add up to 1). --spawn-rate replaces the
     * chance of a species with F in that same scale; zero chances are ignored. */
    float base[NF_COUNT(SPECIES)], btotal = 0;
    for (size_t i = 0; i < NF_COUNT(SPECIES); i++) {
        base[i] = SPECIES[i].weight * g_species_w[i];
        btotal += base[i];
    }
    float wt[NF_COUNT(SPECIES)], total = 0;
    for (size_t i = 0; i < NF_COUNT(SPECIES); i++) {
        float c = btotal > 0 ? base[i] / btotal : 0.0f;
        for (int k = 0; k < g_nrate_ovr; k++)
            if (!strcmp(g_rate_ovr[k].name, SPECIES[i].name)) c = fmaxf(0.0f, g_rate_ovr[k].f);
        wt[i] = count_species(w, SPECIES[i].name) < SPECIES[i].max ? c : 0.0f;
        total += wt[i];
    }
    if (total <= 0) return;
    float r = rng_range(&w->rng, 0, total);
    for (size_t i = 0; i < NF_COUNT(SPECIES); i++) {
        if (wt[i] <= 0) continue;
        r -= wt[i];
        if (r <= 0) { spawn_species(w, SPECIES[i].name); break; }
    }
}

/* ------------------------------------------------------------------ */
/* scene composer: archetype + biome + mirroring, all from the seed */
/* ------------------------------------------------------------------ */

enum { AR_LEFT, AR_RIGHT, AR_FRAME, AR_GROVE, AR_CLEARING, AR_THICKET, AR_COUNT };
static const char *AR_NAMES[AR_COUNT] = { "giant left", "giant right", "trunk frame", "grove", "clearing", "thicket" };
static char g_scene_desc[96];

/* Defaults used without a biome (or when a biome does not have the list): everything is allowed. */
static const char *ALL_TREES[]  = { "trunk", "trunk_beech", "trunk_old", "trunk_ivy", "trunk_birch", "trunk_pine",
                                    "trunk_spruce", "trunk_dead" };
static const char *ALL_STUMPS[] = { "stump", "stump_mossy", "stump_hollow", "snag", "rootplate", "stump_birch" };
static const char *ALL_LOGS[]   = { "log", "log_mossy", "log_hollow", "log_rotten", "log_birch" };
static const char *ALL_BUSHES[] = { "bush", "bush_wide", "bush", "bush_small" };
static const char *ALL_FLOOR[]  = { "litter", "litter", "cones" };
static const char *ALL_PLANTS[] = { "grass", "grass_tall", "fern", "broadleaf", "grass_low", "sprouts", "nettle", "flowers",
                                    "horsetail" };
static const char *ALL_NEAR[]   = { "fern", "broadleaf", "grass_tall", "nettle", "fern", "horsetail" };
static const char *ALL_FAR[]    = { "grass_low", "sprouts", "flowers", "grass_low", "grass" };
static const char *ALL_BIGLEAF[] = { "butterbur", "butterbur", "butterbur_big", "hosta", "hosta", "hosta_big" };
static const char *ALL_FUNGI[]  = { "mushrooms", "mushrooms", "mushroom_red", "mushroom_glow" };
#define BPICK(key, def) bpick(w, r, key, def, (int)NF_COUNT(def))

/* Branches on a tree: branch type from the tree's mapping (property "branch"), pointing towards the
 * middle of the screen, spread over the height; extras by species (vine on deciduous, lichen on conifers). */
/* What hangs from a branch: a vine on deciduous trees, lichen on conifers and dead wood, now and then a spider,
 * a web. toward = 1 when the branch grows to the right of bx. */
static void decorate_branch(world_t *w, rng_t *r, float bx, float by, int z, int toward, int lichen)
{
    float dir = toward ? 1.0f : -1.0f;
    float u = rng_float(r);
    if (lichen) {
        if (u < 0.45f) world_add_object(w, "hanging_moss", bx + dir * rng_range(r, 10, 26), by + 2, z - 4, 0, rng_next(r) | 1);
    } else {
        if (u < 0.3f) world_add_object(w, "vine", bx + dir * rng_range(r, 12, 30), by + 2, z - 4, 0, rng_next(r) | 1);
        else if (u < 0.45f) world_add_object(w, "hanging_moss", bx + dir * rng_range(r, 10, 28), by + 2, z - 4, 0, rng_next(r) | 1);
    }
    if (rng_chance(r, 0.3f)) world_add_object(w, "spider", bx + dir * rng_range(r, 6, 22), by + 3, z - 3, 0, 0);
    if (rng_chance(r, 0.25f)) world_add_object(w, "web", bx + (toward ? 0 : -18), by + 5, z - 4, 0, rng_next(r) | 1);
}

static void add_branches(world_t *w, rng_t *r, int t, float x, int z, int nmin, int nmax, int decorate)
{
    const sprite_t *ts = w->obj[t].spr;
    const char *bname = sprite_prop(ts, "branch");
    if (!bname || !lib_find(w->lib, bname)) bname = "branch";
    const char *wv = sprite_prop(ts, "width");
    float half = (wv ? (float)atoi(wv) : 20.0f) * 0.5f;
    int conifer = sprite_has_tag(ts, "pine") || sprite_has_tag(ts, "spruce");
    int dead = sprite_has_tag(ts, "dead");
    int toward = x < (float)w->w * 0.5f;              /* 1 = branches to the right */
    int nb = rng_between(r, nmin, nmax);
    /* a tall window has more trunk to cover: more branches (1 up to 150 px, then proportionally) */
    if (w->h > 150) nb = (int)lroundf((float)nb * (float)w->h / 150.0f);
    float ys[24];
    int ny = 0;
    for (int i = 0; i < nb * 3 && ny < nb && ny < 24; i++) {
        float by = (float)w->h * rng_range(r, 0.06f, 0.55f);
        int ok = by < world_ground(w, x) - 22.0f;
        for (int k = 0; k < ny; k++) if (fabsf(ys[k] - by) < 9.0f) ok = 0;
        if (!ok) continue;
        ys[ny++] = by;
        /* alternating to both sides - also by the screen edge, where the outward ones run out of the picture (the
         * forest goes on); a tree beyond the edge only reaches in (its outward branches would not be seen) */
        int inside = x > 0 && x < (float)w->w;
        int side = inside ? (ny % 2 ? toward : !toward) : toward;
        float bx = x + (side ? half - 3 : -half + 3);
        int br = world_add_object(w, bname, bx, by, z - 2, !side, rng_next(r) | 1);
        if (br >= 0) world_places_from_object(w, br);
        if (decorate) decorate_branch(w, r, bx, by, z, side, conifer || dead);
    }
}

/* Branches reaching into the picture from a tree just beyond the left (side 0) or right (side 1) screen edge: the
 * thick end sits a few pixels outside, so the scene is framed as if the forest went on. Branch kind from the
 * biome's trees; they are real branches (owls perch, squirrels and martens walk, bats hang). */
static void add_edge_branches(world_t *w, rng_t *r, int side, const char *tree)
{
    const sprite_t *ts = lib_find(w->lib, tree);
    const char *bname = ts ? sprite_prop(ts, "branch") : NULL;
    if (!bname || !lib_find(w->lib, bname)) bname = "branch";
    int conifer = ts && (sprite_has_tag(ts, "pine") || sprite_has_tag(ts, "spruce"));
    int dead = ts && sprite_has_tag(ts, "dead");
    int nb = rng_between(r, 1, 3);
    if (w->h > 150) nb = (int)lroundf((float)nb * (float)w->h / 150.0f);
    float ys[24];
    int ny = 0;
    for (int i = 0; i < nb * 4 && ny < nb && ny < 24; i++) {
        float by = (float)w->h * rng_range(r, 0.05f, 0.5f);
        float edge = side ? (float)w->w - 1.0f : 0.0f;
        int ok = by < world_ground(w, edge) - 24.0f;
        for (int k = 0; k < ny; k++) if (fabsf(ys[k] - by) < 10.0f) ok = 0;
        if (!ok) continue;
        ys[ny++] = by;
        float bx = side ? (float)w->w + rng_range(r, 1, 8) : -rng_range(r, 1, 8);
        int z = rng_between(r, 86, 92);
        int br = world_add_object(w, bname, bx, by, z - 2, side, rng_next(r) | 1);
        if (br >= 0) world_places_from_object(w, br);
        decorate_branch(w, r, bx, by, z, !side, conifer || dead);
    }
}

static void place_trunk_named(world_t *w, rng_t *r, float x, const char *name, int z)
{
    int t = world_add_object(w, name, x, world_ground(w, x) + 3, z, 0, rng_next(r) | 1);
    if (t < 0) return;
    world_places_from_object(w, t);
    const char *wv = sprite_prop(w->obj[t].spr, "width");
    float half = (wv ? (float)atoi(wv) : 20.0f) * 0.5f;
    int right = x < (float)w->w * 0.5f;
    world_add_object(w, "roots", x + (right ? half - 6 : -half + 6), world_ground(w, x) - 3, z + 3, !right, rng_next(r) | 1);
    /* a tree in the picture: 2–4 branches; a tree beyond the edge: 1–2 (they reach into the picture) */
    int inside = x > 0 && x < (float)w->w;
    add_branches(w, r, t, x, z, inside ? 2 : 1, inside ? 4 : 2, 1);
    if (rng_chance(r, 0.6f))
        world_add_object(w, rng_chance(r, 0.4f) ? "mushroom_glow" : "mushrooms", x + (right ? half + 2 : -half - 2),
                         world_ground(w, x) + 1, z + 14, 0, rng_next(r) | 1);
}

/* a tree in the middle ground (in fog), `lift` px above the ground line (further back = higher), thinner by `scale`;
 * a climbable one also gets its paths and branches */
static void place_mid_tree(world_t *w, rng_t *r, float x, const char *name, int z, float scale, float lift, int climb)
{
    gen_set_tree_scale(scale);
    int t = world_add_object(w, name, x, world_ground(w, x) - lift, z, rng_chance(r, 0.5f), rng_next(r) | 1);
    gen_set_tree_scale(1.0f);
    if (t < 0 || !climb) return;
    world_places_from_object(w, t);
    add_branches(w, r, t, x, z, 0, 2, 0);
}

/* Rows of trees between the far silhouettes and the main trunks. The further back a row, the thinner its trees,
 * the higher their foot on the screen, the denser they stand and the deeper they are in the fog (the depth does
 * it); only the nearest row can be climbed (and has branches). */
static const struct {
    int   z0, z1;               /* depth */
    float s0, s1;               /* trunk thickness */
    float gap0, gap1;           /* px from one tree to the next */
    float lift0, lift1;         /* px above the ground line */
    int   climb;
} TREE_ROWS[] = {
    { 50, 56, 0.40f, 0.50f, 14.0f, 28.0f, 7.0f, 10.0f, 0 },
    { 62, 68, 0.58f, 0.68f, 24.0f, 44.0f, 4.0f, 6.0f, 0 },
    { 74, 80, 0.78f, 0.88f, 40.0f, 75.0f, 1.0f, 3.0f, 1 },
};

/* Clearings: stretches [c - hw, c + hw] where the rows of trees thin out and the canopy opens. How open x is: 1 in
 * the middle, fading out over the outer 40 % (soft edges, no sharp wall of trees), 0 outside. */
typedef struct { float c, hw; } gap_t;

static float gap_open(const gap_t *g, int n, float x)
{
    float o = 0;
    for (int i = 0; i < n; i++) o = fmaxf(o, clampf((g[i].hw - fabsf(x - g[i].c)) / (g[i].hw * 0.4f), 0.0f, 1.0f));
    return o;
}

/* how much each row of trees thins out in a clearing (a few trunks stand out in it, further back) */
static const float ROW_OPEN[] = { 0.85f, 0.95f, 1.0f };

/* The fallen tree of the same kind as a standing one ("trunk_birch" -> "fallen_birch"). */
static const char *fallen_for(const char *tree)
{
    static const char *const MAP[][2] = {
        { "trunk_beech", "fallen_beech" }, { "trunk_birch", "fallen_birch" }, { "trunk_pine", "fallen_pine" },
        { "trunk_spruce", "fallen_spruce" }, { "trunk_old", "fallen_old" }, { "trunk_dead", "fallen_dead" },
        { "trunk_giant", "fallen_old" },
    };
    for (size_t i = 0; i < NF_COUNT(MAP); i++)
        if (!strcmp(tree, MAP[i][0])) return MAP[i][1];
    return "fallen";                                   /* oak, ivy */
}

/* A trunk right in front of the camera at one edge of the screen, half out of the picture: thick, its foot low on
 * the screen (close), in front of the creatures. It frames the scene; nothing climbs it. */
static void place_front_trunk(world_t *w, rng_t *r, int side, const char *name)
{
    int z = w->fg_z + 50;
    float x = side ? (float)w->w + rng_range(r, 0.0f, 8.0f) : -rng_range(r, 0.0f, 8.0f);
    gen_set_tree_scale(rng_range(r, 1.5f, 1.9f));
    world_add_object(w, name, x, world_ground_at(w, x, (float)z) + 4.0f, z, side, rng_next(r) | 1);
    gen_set_tree_scale(1.0f);
    world_log(w, "a %s close in front, at the %s edge", name, side ? "right" : "left");
}

static void place_main_trunk(world_t *w, rng_t *r, float x, int z)
{
    place_trunk_named(w, r, x, BPICK("trees", ALL_TREES), z);
}

static int too_close(const float *xs, int n, float x, float d)
{
    for (int i = 0; i < n; i++) if (fabsf(xs[i] - x) < d) return 1;
    return 0;
}

/* Foreground tuning (--grass-density, --grass-spread, --grass-zspread); the defaults: density and spread 1, the plants
 * (and the ground the creatures walk on) reach down to the bottom edge (zspread 3). */
float g_fg_density = 1.0f, g_fg_spread = 1.0f, g_fg_zspread = 3.0f;

/* Gap to the next foreground plant: [lo, hi] scaled by 1/density; spread scales the randomness around the mean. */
static float fg_gap(rng_t *r, float lo, float hi)
{
    float mid = (lo + hi) * 0.5f, half = (hi - lo) * 0.5f * g_fg_spread;
    float g = (mid + rng_range(r, -half, half)) / (g_fg_density > 0.05f ? g_fg_density : 0.05f);
    return g < 1.5f ? 1.5f : g;
}

/* Depth of a foreground plant: centre +- half-range, the range scaled by zspread. */
static int fg_z(rng_t *r, int centre, int half)
{
    return centre + rng_between(r, -half, half) * g_fg_zspread;
}

/* --grass-zspread above 1 also plants in front of the usual strip, down the dirt towards the bottom edge:
 * 2 = half way, 3 or more = all the way. The lower a plant stands, the nearer it is (drawn in front).
 * Returns 0..1 (the depth within that extra area, for z) and sets *dy (the extra y, in pixels);
 * `below` = how far under the ground line the plant already stands. At zspread <= 1 nothing changes
 * (and no random numbers are drawn, so existing seeds look the same). */
static float fg_extra(world_t *w, rng_t *r, float x, float below, float *dy)
{
    float frac = fminf(1.0f, (g_fg_zspread - 1.0f) * 0.5f);
    *dy = 0;
    if (frac <= 0) return 0;
    float room = (float)w->h - 1.0f - (world_ground(w, x) + below);
    float t = rng_float(r) * frac;
    *dy = room > 0 ? t * room : 0;
    return t;
}

/* Trunk / background-tree height for a window of h pixels: 128 up to 150, higher above that so
 * that the trees always reach beyond the top edge (and are clipped there) instead of ending in the air. */
static int tree_height_for(int h)
{
    if (h <= 150) return 128;
    int t = (int)(0.92f * (float)h) + 24;
    return clampi((t + 31) / 32 * 32, 160, 640);
}

static void build_scene(world_t *w, uint64_t seed)
{
    gen_set_tree_height(tree_height_for(w->h));
    w->ext_frac = fminf(1.0f, fmaxf(0.0f, (g_fg_zspread - 1.0f) * 0.5f));     /* creatures use the extended ground too */
    rng_t r = rng_seed(seed ^ 0x5eedu);
    int W = w->w;
    int ar = rng_int(&r, AR_COUNT);
    g_biome = choose_biome(w->lib, &r);
    apply_biome(w, &r);
    snprintf(g_scene_desc, sizeof g_scene_desc, "%s, %s", AR_NAMES[ar], biome_label());
#define BP(key, def) bpick(w, &r, key, def, (int)NF_COUNT(def))
#define G(x) world_ground(w, (x))
#define SD (rng_next(&r) | 1)
#define FLIP rng_chance(&r, 0.5f)

    /* 2. main trunks by archetype */
    float trunks[8];
    int nt = 0;
    switch (ar) {
    case AR_LEFT:  trunks[nt++] = (float)W * rng_range(&r, 0.04f, 0.14f); break;
    case AR_RIGHT: trunks[nt++] = (float)W * rng_range(&r, 0.86f, 0.96f); break;
    case AR_FRAME: trunks[nt++] = (float)W * rng_range(&r, 0.02f, 0.1f);
                   trunks[nt++] = (float)W * rng_range(&r, 0.9f, 0.98f); break;
    case AR_GROVE: {
        int n = 3 + (W > 160);
        for (int i = 0; i < n; i++)
            trunks[nt++] = (float)W * ((float)i + rng_range(&r, 0.25f, 0.75f)) / (float)n;
        break;
    }
    case AR_CLEARING: if (rng_chance(&r, 0.6f)) trunks[nt++] = rng_chance(&r, 0.5f) ? -4.0f : (float)W + 4.0f; break;
    case AR_THICKET: trunks[nt++] = (float)W * rng_range(&r, 0.3f, 0.7f); break;
    }

    /* 2b. clearings: stretches where the rows of trees thin out, the canopy opens to the night sky and the moon
     *     shines down on low grass and flowers; a clearing scene is one big one, elsewhere 0-2 small ones away
     *     from the main trunks */
    gap_t gaps[2];
    int ng = 0;
    if (rng_chance(&r, ar == AR_CLEARING ? 1.0f : ar == AR_THICKET ? 0.15f : ar == AR_GROVE ? 0.4f : 0.65f)) {
        int want = ar != AR_CLEARING && W > 200 && rng_chance(&r, 0.3f) ? 2 : 1;
        for (int tries = 0; tries < 30 && ng < want; tries++) {
            float hw = ar == AR_CLEARING ? (float)W * rng_range(&r, 0.28f, 0.38f)
                                         : fminf(70.0f, (float)W * rng_range(&r, 0.1f, 0.17f));
            float c = ar == AR_CLEARING ? (float)W * rng_range(&r, 0.4f, 0.6f) : rng_range(&r, hw * 0.6f, (float)W - hw * 0.6f);
            int ok = 1;
            if (ar != AR_CLEARING)
                for (int i = 0; i < nt; i++) if (fabsf(trunks[i] - c) < hw * 0.8f) ok = 0;
            for (int k = 0; k < ng; k++) if (fabsf(gaps[k].c - c) < gaps[k].hw + hw + 20.0f) ok = 0;
            if (!ok) continue;
            gaps[ng].c = c;
            gaps[ng].hw = hw;
            ng++;
            world_log(w, "a clearing at x %d-%d", (int)(c - hw), (int)(c + hw));
        }
    }

    /* 1. deep background: a dense row of distant trunks in fog + rear bushes; across a clearing the far edge of the
     *    forest instead (crowns against the sky) */
    for (float x = rng_range(&r, -8, 4); x < (float)W + 10; x += rng_range(&r, 7, 20)) {
        if (rng_float(&r) < gap_open(gaps, ng, x) * 1.6f - 0.3f) continue;
        world_add_object(w, rng_chance(&r, 0.85f) ? "tree_far" : BP("trees", ALL_TREES), x,
                         G(x) - rng_range(&r, 6, 14), rng_between(&r, 22, 48), FLIP, SD);
    }
    if (ng) {
        float conifer = 0, total = 0;
        const char *tl = g_biome ? sprite_prop(g_biome, "trees") : NULL;
        for (int i = 0; i < (int)NF_COUNT(ALL_TREES); i++) {
            float wt = tl ? fmaxf(0.0f, list_weight(tl, ALL_TREES[i])) : 1.0f;
            total += wt;
            if (strstr(ALL_TREES[i], "spruce") || strstr(ALL_TREES[i], "pine")) conifer += wt;
        }
        for (int k = 0; k < ng; k++) {
            gen_set_clearing((int)(gaps[k].hw * 2.0f + 60.0f), (int)((float)w->h * rng_range(&r, 0.32f, 0.42f)), 0,
                             total > 0 ? conifer / total : 0.5f);
            world_add_object(w, "treeline", gaps[k].c, G(gaps[k].c) - rng_range(&r, 8, 11), 18, FLIP, SD);
        }
    }
    for (float x = rng_range(&r, -10, 10); x < (float)W + 20; x += rng_range(&r, 26, 50))
        world_add_object(w, rng_chance(&r, 0.5f) ? "bush_wide" : "bush", x, G(x) - rng_range(&r, 3, 7),
                         rng_between(&r, 50, 58), FLIP, SD);

    /* 3. middle ground: rows of trees in the fog, thinner and denser the further back (a thicket has more); in a
     *    clearing they thin out; the nearest row keeps away from the main trunks (it can be climbed, the paths
     *    must not touch) */
    float rowgap = ar == AR_THICKET ? 0.75f : 1.0f;
    for (int row = 0; row < (int)NF_COUNT(TREE_ROWS); row++) {
        for (float x = rng_range(&r, -10.0f, TREE_ROWS[row].gap0); x < (float)W + 10.0f;
             x += rng_range(&r, TREE_ROWS[row].gap0, TREE_ROWS[row].gap1) * rowgap) {
            if (rng_float(&r) < gap_open(gaps, ng, x) * ROW_OPEN[row]) continue;
            if (TREE_ROWS[row].climb && (too_close(trunks, nt, x, 26) || x < 6.0f || x > (float)W - 6.0f)) continue;
            place_mid_tree(w, &r, x, BP("trees", ALL_TREES), rng_between(&r, TREE_ROWS[row].z0, TREE_ROWS[row].z1),
                           rng_range(&r, TREE_ROWS[row].s0, TREE_ROWS[row].s1),
                           rng_range(&r, TREE_ROWS[row].lift0, TREE_ROWS[row].lift1), TREE_ROWS[row].climb);
        }
    }
    for (int i = 0; i < nt; i++) place_main_trunk(w, &r, trunks[i], rng_between(&r, 88, 92));
    /* now and then a trunk right in front of the camera at an edge (not where a main trunk stands already) */
    if (rng_chance(&r, ar == AR_THICKET ? 0.65f : ar == AR_CLEARING ? 0.2f : 0.45f)) {
        int side = rng_chance(&r, 0.5f);
        int taken = 0;
        for (int i = 0; i < nt; i++)
            if (side ? trunks[i] > (float)W * 0.9f : trunks[i] < (float)W * 0.1f) taken = 1;
        if (!taken) place_front_trunk(w, &r, side, BP("trees", ALL_TREES));
    }
    /* branches from trees beyond the screen edges, where no main trunk stands near that edge (its own random
     * stream: the rest of the scene of an existing seed stays the same) */
    {
        rng_t er = rng_seed(seed ^ 0xed9eb4a7u);
        for (int side = 0; side < 2; side++) {
            int taken = 0;
            for (int i = 0; i < nt; i++)
                if (side ? trunks[i] > (float)W * 0.82f : trunks[i] < (float)W * 0.18f) taken = 1;
            if (taken || !rng_chance(&er, 0.75f)) continue;
            add_edge_branches(w, &er, side, bpick(w, &er, "trees", ALL_TREES, (int)NF_COUNT(ALL_TREES)));
        }
    }

    /* 4. overhead: canopies, open above the clearings: the night sky behind (now and then with the moon), a
     *    moonbeam down into each clearing and a patch of moonlight on its ground; elsewhere a stray moonbeam */
    float cstep = rng_range(&r, 35, 60);
    for (float x = rng_range(&r, -20, 20); x < (float)W + 20; x += cstep * rng_range(&r, 0.8f, 1.3f)) {
        if (gap_open(gaps, ng, x) > 0.35f) continue;
        world_add_object(w, "canopy", x, -rng_range(&r, 1, 6), rng_between(&r, 66, 112), FLIP, SD);
    }
    for (int k = 0; k < ng; k++) {
        gen_set_clearing((int)(gaps[k].hw * 2.0f + 50.0f), (int)((float)w->h * 0.62f), k == 0 && rng_chance(&r, 0.55f), 0);
        world_add_object(w, "sky_gap", gaps[k].c, 0, 2, 0, SD);
        world_add_object(w, "moonbeam", gaps[k].c + rng_range(&r, 8.0f, 22.0f), 0, 140, 0, SD);
        gen_set_clearing((int)(gaps[k].hw * 1.6f), 9, 0, 0);
        world_add_object(w, "moonpool", gaps[k].c, G(gaps[k].c) + 4.0f, 99, 0, SD);
    }
    if (rng_chance(&r, ng ? 0.25f : 0.55f))
        world_add_object(w, "moonbeam", rng_range(&r, (float)W * 0.2f, (float)W * 0.95f), 0, 140, 0, SD);

    /* 5. bushes with hideouts */
    int nbush = ar == AR_THICKET ? 4 + W / 80 : ar == AR_CLEARING ? 1 + W / 120 : 2 + W / 110;
    float bx[16];
    int nbx = 0;
    for (int tries = 0; tries < 60 && nbx < nbush && nbx < 16; tries++) {
        float x = rng_range(&r, 10, (float)W - 10);
        if (too_close(trunks, nt, x, 18) || too_close(bx, nbx, x, ar == AR_THICKET ? 22 : 34)) continue;
        if (gap_open(gaps, ng, x) > 0.5f) continue;            /* (no bushes out in a clearing) */
        bx[nbx++] = x;
        int b = world_add_object(w, BP("bushes", ALL_BUSHES), x, G(x) + 1, rng_between(&r, 88, 91), FLIP, SD);
        if (b >= 0) world_places_from_object(w, b);
    }

    /* 6. middle layer: saplings, stumps, boulders, fallen wood, brushwood */
    int nsap = ar == AR_THICKET ? 3 + W / 60 : rng_between(&r, 0, 1 + W / 100);
    for (int i = 0; i < nsap; i++) {
        float x = rng_range(&r, 0, (float)W);
        world_add_object(w, "sapling", x, G(x) + 1, rng_between(&r, 86, 94), FLIP, SD);
    }
    int nstump = ar == AR_CLEARING ? rng_between(&r, 1, 3) : rng_between(&r, 0, 1);
    for (int i = 0; i < nstump; i++) {
        float x = rng_range(&r, 12, (float)W - 12);
        int o = world_add_object(w, BP("stumps", ALL_STUMPS), x, G(x) + 2, rng_between(&r, 94, 98), FLIP, SD);
        if (o >= 0) world_places_from_object(w, o);
    }
    float rocks = bnum("rocks", 1.0f);           /* biome multiplier for boulders and stones */
    int nboulder = (int)lroundf((float)(ar == AR_CLEARING ? rng_between(&r, 1, 2) : rng_between(&r, 0, 1)) * rocks);
    for (int i = 0; i < nboulder; i++) {
        float x = rng_range(&r, 12, (float)W - 12);
        int o = world_add_object(w, "boulder", x, G(x) + 3, rng_between(&r, 94, 99), FLIP, SD);
        if (o >= 0) world_places_from_object(w, o);
    }
    int nlog = ar == AR_CLEARING ? rng_between(&r, 1, 2) : rng_between(&r, 0, 1 + (W > 140));
    for (int i = 0; i < nlog; i++) {
        float x = rng_range(&r, (float)W * 0.15f, (float)W * 0.9f);
        int o = world_add_object(w, BP("logs", ALL_LOGS), x, G(x) + 1, rng_between(&r, 95, 99), FLIP, SD);
        if (o >= 0) world_places_from_object(w, o);
    }
    if (rng_chance(&r, ar == AR_THICKET ? 0.9f : 0.5f)) {
        float x = rng_range(&r, 20, (float)W - 20);
        int o = world_add_object(w, "brushwood", x, G(x) + 1, 95, FLIP, SD);
        if (o >= 0) world_places_from_object(w, o);
    }
    /* fallen trees of the forest's own kinds, uprooted or snapped (their own random stream: the rest of a seed's
     * scene stays as it was); most often out in a clearing, where the wind could get at them */
    int fallen_x0[2], fallen_x1[2], nfallen = 0;
    {
        rng_t fr = rng_seed(seed ^ 0xfa11e7u);
        int nf = rng_chance(&fr, ng ? 0.6f : ar == AR_THICKET ? 0.3f : 0.22f);
        if (nf && W > 200 && rng_chance(&fr, 0.2f)) nf++;
        int lx0 = 0, lx1 = -1;                              /* where the last one lies: the next one not on it */
        for (int i = 0; i < nf; i++) {
            float x = rng_range(&fr, (float)W * 0.2f, (float)W * 0.8f);
            if (ng && rng_chance(&fr, 0.7f)) {
                const gap_t *g = &gaps[rng_int(&fr, ng)];
                x = g->c + rng_range(&fr, -g->hw * 0.5f, g->hw * 0.5f);
            }
            if (x > (float)lx0 - 30.0f && x < (float)lx1 + 30.0f) continue;
            gen_set_fallen_max((int)((float)W * 0.45f));
            int o = world_add_object(w, fallen_for(bpick(w, &fr, "trees", ALL_TREES, (int)NF_COUNT(ALL_TREES))), x,
                                     G(x) + 4.0f, rng_between(&fr, 100, 104), rng_chance(&fr, 0.5f), rng_next(&fr) | 1);
            gen_set_fallen_max(140);
            if (o < 0) continue;
            world_places_from_object(w, o);
            lx0 = w->obj[o].bx0;
            lx1 = w->obj[o].bx1;
            if (nfallen < 2) { fallen_x0[nfallen] = lx0; fallen_x1[nfallen] = lx1; nfallen++; }
            world_log(w, "a %s lies at x %d-%d", w->obj[o].spr->name, w->obj[o].bx0, w->obj[o].bx1);
        }
    }

    /* 7. ground */
    for (int i = 0; i < W / 26; i++) {
        float x = rng_range(&r, 0, (float)W);
        world_add_object(w, BP("floor", ALL_FLOOR), x, G(x) + 3, 98, 0, SD);
    }
    for (int i = 0; i < (int)lroundf((float)(1 + W / 60) * bnum("moss", 1.0f)); i++) {
        float x = rng_range(&r, 0, (float)W);
        world_add_object(w, "moss_patch", x, G(x) + 3, 99, 0, SD);
    }
    /* puddles: expected count (biome "puddles"), the fraction is a chance */
    float pud = bnum("puddles", ar == AR_CLEARING ? 0.8f : 0.35f);
    int npud = (int)pud + rng_chance(&r, pud - floorf(pud));
    for (int i = 0; i < npud; i++) {
        float x = rng_range(&r, (float)W * 0.1f, (float)W * 0.9f);
        if (ng && rng_chance(&r, 0.6f)) {                       /* most often out in a clearing */
            const gap_t *g = &gaps[rng_int(&r, ng)];
            x = clampf(g->c + rng_range(&r, -g->hw * 0.6f, g->hw * 0.6f), (float)W * 0.1f, (float)W * 0.9f);
        }
        world_add_object(w, "puddle", x, G(x) + 5, 99, 0, SD);
    }
    /* a clearing's meadow: low grass and flowers all over it (not over a fallen tree) */
    for (int k = 0; k < ng; k++)
        for (float x = gaps[k].c - gaps[k].hw * 0.85f; x < gaps[k].c + gaps[k].hw * 0.85f; x += fg_gap(&r, 3.0f, 8.0f)) {
            const char *pl = BP("plants_far", ALL_FAR);
            float y = G(x) + rng_range(&r, 1, 3);
            int z = rng_between(&r, 99, 104), fl = FLIP;
            uint64_t sd = SD;
            int under = 0;
            for (int i = 0; i < nfallen; i++) if (x > (float)fallen_x0[i] && x < (float)fallen_x1[i]) under = 1;
            if (!under) world_add_object(w, pl, x, y, z, fl, sd);
        }
    for (int i = 0; i < rng_between(&r, 1, 4); i++) {
        float x = rng_range(&r, 0, (float)W);
        world_add_object(w, BP("fungi", ALL_FUNGI), x, G(x) + 2, 106, 0, SD);
    }
    /* butterbur: clumps of huge leaves at the creatures' depth (a dry spot in the rain); expected count
     * per 200 px of width (biome "big_leaves"), kept apart */
    {
        float nb = bnum("big_leaves", 0.7f) * (float)W / 200.0f;
        int n = (int)nb + rng_chance(&r, nb - floorf(nb));
        if (n < 1 && W >= 100) n = 1;          /* always one roof, or the rain has nowhere to be waited out */
        float placed[16];
        int np = 0;
        for (int i = 0, tries = 0; i < n && np < 16 && tries < 60; tries++) {
            float x = rng_range(&r, 24, (float)W - 24);
            if (too_close(placed, np, x, 70)) continue;
            int z = rng_between(&r, 100, 106);
            int o = world_add_object(w, BP("big_leaf", ALL_BIGLEAF), x, world_ground_at(w, x, (float)z) + 1, z, FLIP, SD);
            if (o >= 0) world_places_from_object(w, o);
            placed[np++] = x;
            i++;
        }
    }
    for (int i = 0; i < (int)lroundf((float)(1 + W / 70) * rocks); i++) {
        float x = rng_range(&r, 0, (float)W);
        world_add_object(w, "stone", x, G(x) + 4, 108, 0, SD);
    }

    /* 8. foreground in three depth bands (not everything in one layer), with wider spacing:
     *    far and low (just in front of the creatures) -> middle -> near, big and sparse (closest to the camera) */
    float step0 = (ar == AR_THICKET ? 5.0f : ar == AR_CLEARING ? 11.0f : 7.0f) * 1.45f
                / fmaxf(0.1f, bnum("plant_density", 1.0f));
    /* far band: low grass and small flowers, slightly in front of the creatures */
    for (float x = rng_range(&r, -4, 8); x < (float)W + 10; x += fg_gap(&r, step0 * 2.4f, step0 * 5.0f)) {
        float dy, e = fg_extra(w, &r, x, 6, &dy);
        world_add_object(w, BP("plants_far", ALL_FAR), x, G(x) + rng_range(&r, 2, 6) + dy,
                         fg_z(&r, 112, 4) + (int)(e * 60), FLIP, SD);
    }
    /* middle band: the main undergrowth */
    for (float x = rng_range(&r, -6, 6); x < (float)W + 10; x += fg_gap(&r, step0 * 1.9f, step0 * 4.2f)) {
        float dy, e = fg_extra(w, &r, x, 11, &dy);
        world_add_object(w, BP("plants", ALL_PLANTS), x, G(x) + rng_range(&r, 4, 11) + dy,
                         fg_z(&r, w->fg_z - 2, 6) + (int)(e * 60), FLIP, SD);
    }
    /* near band: big plants, sparse, closest to the camera and lowest on the screen */
    for (float x = rng_range(&r, -10, 20); x < (float)W + 12; x += fg_gap(&r, step0 * 4.0f, step0 * 7.5f)) {
        float dy, e = fg_extra(w, &r, x, 15, &dy);
        world_add_object(w, BP("plants_near", ALL_NEAR), x, G(x) + rng_range(&r, 9, 15) + dy,
                         fg_z(&r, w->fg_z + 18, 6) + (int)(e * 60), FLIP, SD);
    }
    for (float x = rng_range(&r, 0, 10); x < (float)W; x += fg_gap(&r, 24, 55))
        world_add_object(w, BP("plants_far", ALL_FAR), x, G(x) + 1, 98, FLIP, SD);

    /* 9. ground mist */
    for (float x = rng_range(&r, 0, 30); x < (float)W + 40; x += rng_range(&r, 45, 90))
        world_add_object(w, "mist", x, G(x) + 2, 115, 0, SD);

    world_link_paths(w);
    weather_begin(w, g_weather_arg);
    gen_set_tree_height(128);          /* the gallery and later regenerations use normal-sized shapes */
#undef BP
#undef G
#undef SD
#undef FLIP
}

/* Screensaver: the same scene as the playground (build_scene), without HUD and controls,
 * any key quits. After scene_time seconds the scene is replaced by a new one (different seed). */
int saver_run(library_t *lib, uint64_t seed, float scene_time)
{
    if (term_init() != 0) {
        fprintf(stderr, "nightfall: an interactive terminal is required\n");
        return 1;
    }
    int cols, rows;
    term_size(&cols, &rows);
    screen_t sc;
    raster_t r;
    screen_init(&sc, cols, rows);
    raster_init(&r, cols, rows * 2);
    r.fog = mkrgb(6, 12, 14);
    r.fog_near = 100;
    r.fog_far = 40;
    r.fog_max = 0.8f;
    world_t *w = malloc(sizeof *w);
    if (!w) return 1;
    world_init(w, lib, cols, rows * 2, seed);
    build_scene(w, seed);
    for (int i = 0; i < 3; i++) director(w, 100.0f);
    if (g_event_arg) event_start(w, g_event_arg);
    float scene_age = 0;
    double last = term_now();
    while (!term_quit_requested()) {
        int rebuild = 0;
        if (term_resized()) {
            term_size(&cols, &rows);
            screen_resize(&sc, cols, rows);
            raster_resize(&r, cols, rows * 2);
            rebuild = 1;
        }
        if (scene_time > 0 && scene_age > scene_time) {
            seed = seed * 6364136223846793005ull + 1442695040888963407ull;
            rebuild = 1;
            sc.force = 1;
        }
        if (rebuild) {
            world_free(w);
            world_init(w, lib, cols, rows * 2, seed);
            build_scene(w, seed);
            for (int i = 0; i < 3; i++) director(w, 100.0f);
            scene_age = 0;
        }
        if (term_key() != KEY_NONE) break;
        double now = term_now();
        float dt = fminf(0.1f, (float)(now - last));
        last = now;
        scene_age += dt;
        director(w, dt);
        world_update(w, dt);
        world_render(w, &r, 0);
        screen_from_raster(&sc, &r, 0);
        screen_flush(&sc);
        term_sleep(1.0 / 12.0 - (term_now() - now));
    }
    world_free(w);
    free(w);
    screen_free(&sc);
    raster_free(&r);
    term_restore();
    return 0;
}

/* Without a terminal: simulates T seconds and saves a world snapshot (testing, debugging). */
/* Headless recording (--record DIR): frames f0000.ppm, f0001.ppm … after the --time warm-up. */
const char *g_rec_dir, *g_rec_follow;
float g_rec_secs, g_rec_fps = 12.0f;
int g_rec_cw, g_rec_ch, g_shot_scale = 4;

static int save_ppm_rect(const raster_t *r, const char *path, int x0, int y0, int cw, int ch, int scale)
{
    FILE *fp = fopen(path, "wb");
    if (!fp) return -1;
    fprintf(fp, "P6\n%d %d\n255\n", cw * scale, ch * scale);
    for (int y = 0; y < ch; y++)
        for (int sy = 0; sy < scale; sy++)
            for (int x = 0; x < cw; x++) {
                rgb_t c = r->c[(y0 + y) * r->w + x0 + x];
                for (int sx = 0; sx < scale; sx++) { fputc(c.r, fp); fputc(c.g, fp); fputc(c.b, fp); }
            }
    fclose(fp);
    return 0;
}

static void record_frames(world_t *w, raster_t *r)
{
    int n = (int)(g_rec_secs * g_rec_fps);
    float dt = 1.0f / g_rec_fps;
    int cw = g_rec_cw > 0 && g_rec_cw < r->w ? g_rec_cw : r->w;
    int ch = g_rec_ch > 0 && g_rec_ch < r->h ? g_rec_ch : r->h;
    float camx = (float)r->w * 0.5f, camy = (float)r->h * 0.6f;
    int have_cam = 0;
    for (int i = 0; i < n; i++) {
        director(w, dt);
        world_update(w, dt);
        world_render(w, r, 0);
        if (g_rec_follow)
            for (int k = 0; k < w->nact; k++) {
                const actor_t *a = &w->act[k];
                if (!a->alive || a->hidden || strcmp(a->spr->name, g_rec_follow) != 0) continue;
                float tx = a->x, ty = a->y - (float)ch * 0.18f;
                if (!have_cam) { camx = tx; camy = ty; have_cam = 1; }
                camx += (tx - camx) * 0.18f;
                camy += (ty - camy) * 0.18f;
                break;
            }
        int x0 = clampi((int)lroundf(camx - (float)cw * 0.5f), 0, r->w - cw);
        int y0 = clampi((int)lroundf(camy - (float)ch * 0.5f), 0, r->h - ch);
        char path[1024];
        snprintf(path, sizeof path, "%s/f%04d.ppm", g_rec_dir, i);
        save_ppm_rect(r, path, x0, y0, cw, ch, g_shot_scale);
    }
}

int play_snapshot(library_t *lib, uint64_t seed, int cols, int rows, float seconds, const char *ppm,
                  const char *const *spawn, int nspawn)
{
    world_t *w = malloc(sizeof *w);
    if (!w) return 1;
    raster_t r;
    raster_init(&r, cols, rows * 2);
    r.fog = mkrgb(6, 12, 14);
    r.fog_near = 100;
    r.fog_far = 40;
    r.fog_max = 0.8f;
    world_init(w, lib, cols, rows * 2, seed);
    build_scene(w, seed);
    for (int i = 0; i < 3; i++) director(w, 100.0f);
    for (int i = 0; i < nspawn; i++) spawn_species(w, spawn[i]);
    if (g_event_arg && !event_start(w, g_event_arg)) fprintf(stderr, "nightfall: could not start event '%s'\n", g_event_arg);
    int logged = 0;
    for (float t = 0; t < seconds; t += 1.0f / 15.0f) {
        director(w, 1.0f / 15.0f);
        world_update(w, 1.0f / 15.0f);
        if (getenv("NF_WIND") && fmodf(w->t, 1.0f) < 1.0f / 15.0f) {
            /* wind debugging: row = 1 s, column = 4 px; character = strength along the wind direction */
            char row[300];
            int n = 0;
            for (int x = 0; x < w->w && n < 290; x += 4) {
                float v = world_wind_at(w, (float)x);
                const char *ramp = " .:-=+*#%@";
                row[n++] = ramp[clampi((int)(fabsf(v) * 8.0f), 0, 9)];
            }
            row[n] = 0;
            printf("%5.0fs dir %+.2f str %.2f |%s|\n", (double)w->t, (double)w->wind_dir, (double)w->wind_str, row);
            continue;
        }
        /* print all new log lines (the ring holds the last 6) */
        unsigned fresh = w->nlog_total - (unsigned)logged;
        if (fresh > (unsigned)w->nlog) fresh = (unsigned)w->nlog;
        for (int i = w->nlog - (int)fresh; i < w->nlog; i++) printf("%s\n", w->log[i]);
        logged = (int)w->nlog_total;
    }
    if (getenv("NF_BENCH")) {
        /* performance: render + conversion to cells + diff, without writing to the terminal */
        screen_t sc;
        screen_init(&sc, cols, rows);
        int frames = 300;
        double t0 = term_now();
        long cells = 0;
        for (int i = 0; i < frames; i++) {
            director(w, 1.0f / 15.0f);
            world_update(w, 1.0f / 15.0f);
            world_render(w, &r, 0);
            screen_from_raster(&sc, &r, 0);
            for (int k = 0; k < sc.w * sc.h; k++)
                if (memcmp(&sc.cur[k], &sc.prev[k], sizeof sc.cur[k])) { cells++; sc.prev[k] = sc.cur[k]; }
        }
        double ms = (term_now() - t0) * 1000.0 / frames;
        printf("bench: %dx%d cells, %.3f ms/frame (%.1f %% of one core at 15 fps), changed cells ~%ld/frame\n",
               cols, rows, ms, ms * 15.0 / 10.0, cells / frames);
        screen_free(&sc);
    }
    if (g_rec_dir && g_rec_secs > 0) record_frames(w, &r);
    world_render(w, &r, getenv("NF_DEBUG") != NULL);
    int rc = ppm ? raster_save_ppm(&r, ppm, g_shot_scale) : 0;
    printf("scene: %s | objects %d, places %d, paths %d, links %d, creatures %d\n", g_scene_desc,
           w->nobj, w->nplace, w->npath, w->nlink, w->population);
    for (int i = 0; i < w->nact; i++)
        if (w->act[i].alive)
            printf("  %-10s#%u %-7s x=%.0f y=%.0f z=%.0f %s%s\n", w->act[i].spr->name, w->act[i].id,
                   intent_name(w->act[i].intent), (double)w->act[i].x, (double)w->act[i].y,
                   (double)w->act[i].zf, w->act[i].hidden ? "hidden" : "",
                   w->act[i].path >= 0 ? (w->path[w->act[i].path].kind == PATH_WALK ? " [on a branch/trunk]" :
                                          w->path[w->act[i].path].kind == PATH_HANG ? " [hanging]" : " [climbing]") : "");
    world_free(w);
    free(w);
    raster_free(&r);
    return rc;
}

int play_run(library_t *lib, const char *assets_dir, uint64_t seed)
{
    (void)assets_dir;
    if (term_init() != 0) {
        fprintf(stderr, "nightfall: an interactive terminal is required\n");
        return 1;
    }
    int cols, rows;
    term_size(&cols, &rows);
    screen_t sc;
    raster_t r;
    screen_init(&sc, cols, rows);
    raster_init(&r, cols, rows * 2);
    r.fog = mkrgb(6, 12, 14);
    r.fog_near = 100;
    r.fog_far = 40;
    r.fog_max = 0.8f;

    world_t *w = malloc(sizeof *w);
    if (!w) return 1;
    world_init(w, lib, cols, rows * 2, seed);
    build_scene(w, seed);
    for (int i = 0; i < 3; i++) director(w, 100.0f);
    if (g_event_arg) event_start(w, g_event_arg);

    int hud = 1, debug = 0, paused = 0;
    float speed = 1.0f;
    double last = term_now();
    while (!term_quit_requested()) {
        if (term_resized()) {
            term_size(&cols, &rows);
            screen_resize(&sc, cols, rows);
            raster_resize(&r, cols, rows * 2);
            world_free(w);
            world_init(w, lib, cols, rows * 2, seed);
            build_scene(w, seed);
        }
        int k;
        while ((k = term_key()) != KEY_NONE) {
            switch (k) {
            case 'q': case KEY_ESC: goto done;
            case 'h': hud = !hud; break;
            case 'd': debug = !debug; break;
            case ' ': paused = !paused; break;
            case '+': case '=': speed = fminf(8.0f, speed * 2.0f); break;
            case '-': speed = fmaxf(0.25f, speed * 0.5f); break;
            case 'n': w->next_spawn = 0; director(w, 0); break;
            case 'W': weather_next(w); break;      /* the next weather pattern now (its fronts start moving) */
            case 'f': event_start(w, "fireflies"); break;   /* the fireflies blink in step, brighter, flash, gone */
            case 'P': event_start(w, "dholes"); break;      /* a deer runs across, a pack of dholes on its heels */
            case 'V': event_start(w, "bats"); break;        /* bats pour out of a hollow and scatter */
            case 'G': event_start(w, "ghost"); break;       /* something unseen walks through (footprints, the fog parts) */
            case 'U': event_start(w, "bear"); break;        /* a bear goes by far back between the trees */
            case 'R': event_start(w, "roe"); break;         /* a roe deer herd far back between the trees */
            case '0': weather_set(w, -1); break;   /* weather: auto again */
            case '1': case '2': case '3': case '4': case '5': case '6': case '7':
                weather_set(w, k - '1'); break;    /* that weather rolls in and stays: clear mist fog drizzle rain rainfog storm */
            case 'L': weather_strike(w, 0); break;  /* a lightning strike now */
            case 'S': weather_strike(w, 1); break;  /* a strike that brings the spirit stag */
            case 'B':                       /* next biome: auto -> each biome -> off */
                biome_cycle(lib);
                world_free(w);
                world_init(w, lib, cols, rows * 2, seed);
                build_scene(w, seed);
                for (int i = 0; i < 3; i++) director(w, 100.0f);
                break;
            case 'l':
                seed = seed * 6364136223846793005ull + 1442695040888963407ull;
                world_free(w);
                world_init(w, lib, cols, rows * 2, seed);
                build_scene(w, seed);
                for (int i = 0; i < 3; i++) director(w, 100.0f);
                break;
            case 'x': spawn_species(w, "fox"); break;
            case 'e': spawn_species(w, "eyes"); break;
            case 'r': spawn_species(w, "rabbit"); break;
            case 's': spawn_species(w, "squirrel"); break;
            case 'o': spawn_species(w, "owl"); break;
            case 'v': spawn_species(w, "bat"); break;
            case 'p': spawn_species(w, "dhole"); break;
            case 'g': spawn_species(w, "spirit"); break;
            case 'j': spawn_species(w, "deer"); break;
            case 'b': spawn_species(w, "boar"); break;
            case 'c': spawn_species(w, "wildcat"); break;
            case 'm': spawn_species(w, "mole"); break;
            case 'w': spawn_species(w, "weasel"); break;
            case 'k': spawn_species(w, "marten"); break;
            default: break;
            }
        }
        double now = term_now();
        float dt = fminf(0.1f, (float)(now - last));
        last = now;
        if (!paused) {
            float sdt = dt * speed;
            director(w, sdt);
            world_update(w, sdt);
        }
        world_render(w, &r, debug);
        screen_from_raster(&sc, &r, 0);
        if (hud) {
            char line[512], head[720], wxd[64];
            weather_describe(w, wxd, sizeof wxd);
            snprintf(head, sizeof head, " NIGHTFALL playground  seed %llu (%s)  weather %s  creatures %d  %.2gx%s  %dx%d cells (%dx%d px)   "
                     "q quit  l new scene  B biome  W weather  1-7 pick  0 auto  L lightning  S spirit stag  f fireflies event  P dhole chase  V bat swarm  G ghost walk  h hud  d places/paths  space pause  +/- time  n spawn  r s x o v e g j b c m w p k = rabbit squirrel fox owl bat eyes spirit deer boar cat mole weasel dhole marten ",
                     (unsigned long long)seed, g_scene_desc, wxd, w->population, (double)speed, paused ? " PAUSED" : "",
                     sc.w, sc.h, r.w, r.h);
            /* the header wraps at word boundaries when the terminal is narrow */
            int y = 0, width = sc.w > 8 ? sc.w : 8;
            for (const char *p = head; *p && y < sc.h / 3 + 1;) {
                int n = (int)strlen(p);
                if (n > width) {
                    n = width;
                    while (n > 1 && p[n] != ' ') n--;       /* break at the last space that fits */
                    if (n <= 1) n = width;
                }
                snprintf(line, sizeof line, "%.*s", n, p);
                screen_text(&sc, 0, y++, line, UI_DIM, &UI_BG);
                p += n;
                while (*p == ' ') p++;
            }
            for (int i = 0; i < w->nact && y < sc.h - 8; i++) {
                actor_t *a = &w->act[i];
                if (!a->alive) continue;
                snprintf(line, sizeof line, " %-9s#%-3u %-7s %s fear %.1f %s", a->spr->name, a->id,
                         intent_name(a->intent), a->hidden ? "(hidden)" : "        ", (double)a->fear,
                         a->step < a->nplan ? "" : "");
                screen_text(&sc, 0, y++, line, a->fear > 0.5f ? UI_HI : UI_FG, NULL);
            }
            for (int i = 0; i < w->nlog; i++) {
                snprintf(line, sizeof line, " %s ", w->log[i]);
                screen_text(&sc, 0, sc.h - w->nlog + i, line, UI_DIM, NULL);
            }
        }
        screen_flush(&sc);
        term_sleep(1.0 / 15.0 - (term_now() - now));
    }
done:
    world_free(w);
    free(w);
    screen_free(&sc);
    raster_free(&r);
    term_restore();
    return 0;
}
