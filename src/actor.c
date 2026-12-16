/* actor.c — creature brain: profile, intent selection, step plan, execution, reactions
 *
 * One creature's cycle per tick:
 *   perception (stimuli) → drives (fear, hunger, fatigue, boredom)
 *   → if needed, interrupting the plan (fleeing, freezing, turning towards a sound)
 *   → executing the current step → when the plan finishes, picking a new intent.
 */
#include "world.h"
#include "noise.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static const char *ANIM_NAMES[A_COUNT] = {
    "idle", "move", "run", "look", "alert", "eat", "groom", "rest", "freeze", "sniff",
    "climb", "climb_down", "appear", "vanish", "sit",
    "hang", "land", "takeoff", "hollow", "hollow_peek", "cling", "play", "swoop", "strike", "carry", "call", "heap", "roll", "drink"
};

static const char *INTENT_NAMES[IN_COUNT] = {
    "none", "wander", "forage", "look", "groom", "rest", "hide", "peek", "leave",
    "climb", "perch", "flee", "follow", "watch", "pass", "hover", "sniff", "emerge", "vanish", "roost", "chase", "frolic", "hunt", "shelter", "wallow", "dig", "bedding", "call", "drink", "meet"
};

const char *intent_name(int i) { return (i >= 0 && i < IN_COUNT) ? INTENT_NAMES[i] : "?"; }

static int find_puddle(const world_t *w, const actor_t *a);

/* ------------------------------------------------------------------ */
/* profile                                                             */
/* ------------------------------------------------------------------ */

static int clip_or(const sprite_t *s, const char *a, const char *b)
{
    int c = a ? sprite_clip_index(s, a) : -1;
    if (c < 0 && b) c = sprite_clip_index(s, b);
    return c;
}

void profile_parse(const sprite_t *s, profile_t *p)
{
    memset(p, 0, sizeof *p);
    const char *mv = sprite_prop(s, "move");
    if (mv) {
        if (strstr(mv, "ground")) p->navmask |= NAV_GROUND;
        if (strstr(mv, "climb")) p->navmask |= NAV_CLIMB;
        if (strstr(mv, "air")) p->navmask |= NAV_AIR;
        if (strstr(mv, "perch")) p->navmask |= NAV_PERCH;
        if (strstr(mv, "hidden")) p->navmask |= NAV_HIDDEN;
    } else {
        p->navmask = NAV_GROUND;
    }
    char buf[NF_NAME];
    p->walk = sprite_prop_sub(s, "speed", "walk", buf, sizeof buf) ? (float)atof(buf) : 10.0f;
    p->run = sprite_prop_sub(s, "speed", "run", buf, sizeof buf) ? (float)atof(buf) : p->walk * 2.5f;
    p->climb = sprite_prop_sub(s, "speed", "climb", buf, sizeof buf) ? (float)atof(buf) : p->walk;

    int idle = clip_or(s, "idle", NULL);
    if (idle < 0) idle = 0;
    for (int a = 0; a < A_COUNT; a++) {
        int c = -1;
        if (sprite_prop_sub(s, "anim", ANIM_NAMES[a], buf, sizeof buf)) {
            /* "a|b|c" = variants */
            for (char *tok = strtok(buf, "|"); tok; tok = strtok(NULL, "|")) {
                int v = sprite_clip_index(s, tok);
                if (v < 0 || p->nvar[a] >= 6) continue;
                p->avar[a][p->nvar[a]++] = (int16_t)v;
            }
            if (p->nvar[a]) c = p->avar[a][0];
        }
        if (c < 0) c = sprite_clip_index(s, ANIM_NAMES[a]);
        p->anim[a] = c;
    }
    /* sensible fallbacks */
    if (p->anim[A_IDLE] < 0) p->anim[A_IDLE] = idle;
    if (p->anim[A_MOVE] < 0) p->anim[A_MOVE] = clip_or(s, "walk", "fly");
    if (p->anim[A_MOVE] < 0) p->anim[A_MOVE] = p->anim[A_IDLE];
    if (p->anim[A_RUN] < 0) p->anim[A_RUN] = p->anim[A_MOVE];
    if (p->anim[A_CLIMB] < 0) p->anim[A_CLIMB] = p->anim[A_MOVE];
    if (p->anim[A_CLIMB_DOWN] < 0) p->anim[A_CLIMB_DOWN] = p->anim[A_CLIMB];
    if (p->anim[A_SIT] < 0) p->anim[A_SIT] = p->anim[A_IDLE];
    if (p->anim[A_CALL] < 0) p->anim[A_CALL] = p->anim[A_LOOK];
    if (p->anim[A_HEAP] < 0) {                         /* sleeping in a heap: as it rests */
        p->anim[A_HEAP] = p->anim[A_REST];
        p->nvar[A_HEAP] = p->nvar[A_REST];
        memcpy(p->avar[A_HEAP], p->avar[A_REST], sizeof p->avar[A_HEAP]);
    }
    for (int a = 0; a < A_COUNT; a++)
        if (p->anim[a] < 0) p->anim[a] = p->anim[A_IDLE];

    const char *iw = sprite_prop(s, "intents");
    if (iw) {
        for (int i = 1; i < IN_COUNT; i++)
            if (sprite_prop_sub(s, "intents", INTENT_NAMES[i], buf, sizeof buf)) p->iw[i] = (float)atof(buf);
    } else {
        p->iw[IN_WANDER] = 1;
    }
    const char *h = sprite_prop(s, "homes");
    if (h) {
        if (strstr(h, "bush")) p->homes |= 1 << PL_ENTRY;
        if (strstr(h, "log") || strstr(h, "stone") || strstr(h, "brushwood") || strstr(h, "stump"))
            p->homes |= 1 << PL_UNDER;
        if (strstr(h, "hollow")) p->homes |= 1 << PL_HOLLOW;
        if (strstr(h, "branch")) p->homes |= 1 << PL_PERCH;
        if (strstr(h, "edge")) p->homes |= 1 << PL_EDGE;
        if (strstr(h, "sett")) p->homes |= 1 << PL_SETT;
    }
    const char *v;
    p->fear = (v = sprite_prop(s, "fear")) ? (float)atof(v) : 0.5f;
    p->curiosity = (v = sprite_prop(s, "curiosity")) ? (float)atof(v) : 0.5f;
    p->rest_min = 4.0f; p->rest_max = 10.0f;
    if ((v = sprite_prop(s, "rest_time"))) sscanf(v, "%f %f", &p->rest_min, &p->rest_max);
    if ((v = sprite_prop(s, "pack"))) p->pack = atoi(v) > 1 ? atoi(v) : 2;
    if ((v = sprite_prop(s, "chases"))) snprintf(p->chases, sizeof p->chases, " %s ", v);
    if ((v = sprite_prop(s, "hunts"))) snprintf(p->hunts, sizeof p->hunts, " %s ", v);
    p->shelter = (v = sprite_prop(s, "shelter")) && strstr(v, "rain");
    p->wary = (v = sprite_prop(s, "wary")) ? (float)atof(v) : 0.0f;
    p->roots = (v = sprite_prop(s, "roots")) ? atoi(v) : 0;
    p->digs = (v = sprite_prop(s, "digs")) && strstr(v, "sett");
    p->aura = (v = sprite_prop(s, "aura")) ? (float)atof(v) : 0.0f;
    p->bound_len = 50.0f; p->bound_h = 8.0f;
    if ((v = sprite_prop(s, "bound"))) sscanf(v, "%f %f", &p->bound_len, &p->bound_h);
    for (int k = 0; k < 4; k++) {
        char fn[16];
        snprintf(fn, sizeof fn, "bound%d", k);
        p->bound_f[k] = v ? sprite_frame_index(s, fn) : -1;
    }
    if (p->bound_f[3] < 0) p->bound_f[0] = -1;
    p->lane = (v = sprite_prop(s, "lane")) ? (float)atof(v) : 0.15f;
    p->rare = (v = sprite_prop(s, "rare")) ? atoi(v) : 0;
    p->burrow = (v = sprite_prop(s, "burrow")) ? atoi(v) : 0;
    if ((v = sprite_prop(s, "scares"))) snprintf(p->scares, sizeof p->scares, " %s ", v);
    if ((v = sprite_prop(s, "meets"))) snprintf(p->meets, sizeof p->meets, " %s ", v);
    p->attracted_glow = (v = sprite_prop(s, "attracted")) && strstr(v, "glow");
    if ((v = sprite_prop(s, "point.head"))) sscanf(v, "%d %d", &p->head_dx, &p->head_dy);
    if ((v = sprite_prop(s, "point.mouth"))) sscanf(v, "%d %d", &p->mouth_dx, &p->mouth_dy);
    if ((v = sprite_prop(s, "point.carry"))) sscanf(v, "%d %d", &p->carry_dx, &p->carry_dy);
    if ((v = sprite_prop(s, "point.hold"))) sscanf(v, "%d %d", &p->hold_dx, &p->hold_dy);
}

/* ------------------------------------------------------------------ */
/* helpers                                                             */
/* ------------------------------------------------------------------ */

static int actor_index(const world_t *w, const actor_t *a) { return (int)(a - w->act); }

/* Transition clip "<clip>_in" / "<clip>_out" or -1. */
static int transition_clip(const sprite_t *s, int clip, const char *suffix)
{
    char name[NF_NAME + 8];
    snprintf(name, sizeof name, "%s%s", s->clips[clip].name, suffix);
    return sprite_clip_index(s, name);
}

static int clip_is(const actor_t *a, int c)
{
    return a->clip == c || a->clip_after == c + 1;
}

static int has_anim(const actor_t *a, int anim) { return a->prof.anim[anim] != a->prof.anim[A_IDLE]; }

/* its `freeze` is a ball (the clip "curl"): it rolls up instead of running away */
static int rolls_up(const actor_t *a)
{
    int c = sprite_clip_index(a->spr, "curl");
    return c >= 0 && a->prof.anim[A_FREEZE] == c;
}

static void set_anim(actor_t *a, int anim)
{
    /* with meat in its mouth it stands holding it (head up) instead of idling or looking round */
    if (a->meat && (anim == A_IDLE || anim == A_LOOK || anim == A_ALERT) && a->prof.anim[A_CARRY] != a->prof.anim[A_IDLE])
        anim = A_CARRY;
    /* on a trunk the still poses seen from the side would sit in the air: a climber clings to the bark instead */
    if (a->nav == NAV_CLIMB && has_anim(a, A_CLING) && anim != A_CLIMB && anim != A_CLIMB_DOWN && anim != A_CLING &&
        anim != A_MOVE && anim != A_RUN)
        anim = A_CLING;
    int n = a->prof.nvar[anim];
    int c = a->prof.anim[anim];
    if (n > 1) {
        /* keep the variant that is already playing, otherwise pick one at random */
        for (int k = 0; k < n; k++)
            if (clip_is(a, a->prof.avar[anim][k])) { a->anim = anim; return; }
        static uint32_t vs = 2463534242u;
        vs ^= vs << 13; vs ^= vs >> 17; vs ^= vs << 5;
        c = a->prof.avar[anim][vs % (uint32_t)n];
    }
    if (c < 0 || c >= a->spr->nclips) c = 0;
    if (a->nav == NAV_PERCH) {
        /* on a branch a shape may have its own version of a clip ("lie_perch": the legs and tail hang down) */
        int pc = transition_clip(a->spr, c, "_perch");
        if (pc >= 0) c = pc;
    }
    a->anim = anim;
    if (clip_is(a, c)) return;
    /* transitions: leaving a clip plays its "_out" (getting up), entering one its "_in" (lying down) */
    int from = a->clip_after ? a->clip_after - 1 : a->clip;
    int out = from >= 0 && from < a->spr->nclips ? transition_clip(a->spr, from, "_out") : -1;
    int in = transition_clip(a->spr, c, "_in");
    if (out >= 0 && a->clip != out) { a->clip = out; a->clip_after = 1 + (in >= 0 ? in : c); }
    else if (in >= 0) { a->clip = in; a->clip_after = 1 + c; }
    else { a->clip = c; a->clip_after = 0; }
    a->ct = 0;
}

/* While a transition clip plays, the creature does not move. */
static int in_transition(const actor_t *a) { return a->clip_after != 0; }

static void plan_clear(actor_t *a) { a->nplan = 0; a->step = 0; a->step_t = 0; a->step_init = 0; }

static step_t *plan_push(actor_t *a, int kind)
{
    if (a->nplan >= MAX_PLAN) return NULL;
    step_t *s = &a->plan[a->nplan++];
    memset(s, 0, sizeof *s);
    s->kind = kind;
    s->place = -1;
    return s;
}

static void push_anim(actor_t *a, int anim, float dur)
{
    step_t *s = plan_push(a, ST_ANIM);
    if (s) { s->anim = anim; s->dur = dur; }
}

/* Inserts steps before the current step (interruption). */
static void plan_interrupt(actor_t *a, const step_t *steps, int n)
{
    if (a->nplan + n > MAX_PLAN) { a->nplan = a->step; }
    if (a->nplan + n > MAX_PLAN) return;
    memmove(&a->plan[a->step + n], &a->plan[a->step], sizeof(step_t) * (size_t)(a->nplan - a->step));
    memcpy(&a->plan[a->step], steps, sizeof(step_t) * (size_t)n);
    a->nplan += n;
    a->step_t = 0;
    a->step_init = 0;
}

static float sgnf(float v) { return v < 0 ? -1.0f : 1.0f; }

/* Ground movement split into segments with pauses (irregular, lively movement). */
static void plan_ground_move(world_t *w, actor_t *a, float tx, int run, int z)
{
    if (run) {
        step_t *s = plan_push(a, ST_RUNTO);
        if (s) { s->x = tx; s->z = z; }
        return;
    }
    float x = a->x;
    for (int guard = 0; guard < 6 && fabsf(tx - x) > 1.0f; guard++) {
        /* at most 6 short hops; the last one goes straight to the target, otherwise a long way (to the screen edge)
         * ends early and a creature that is leaving would vanish in the middle of the screen */
        float seg = guard == 5 ? 1.0e6f : rng_range(&w->rng, 14, 40);
        float nx = fabsf(tx - x) <= seg ? tx : x + sgnf(tx - x) * seg;
        step_t *s = plan_push(a, ST_MOVE);
        if (!s) return;
        s->x = nx; s->z = z;
        x = nx;
        if (guard < 4 && fabsf(tx - x) > 1.0f && rng_chance(&w->rng, 0.55f)) {
            static const int pause_anims[] = { A_IDLE, A_SNIFF, A_LOOK, A_IDLE };
            push_anim(a, pause_anims[rng_int(&w->rng, 4)], rng_range(&w->rng, 0.4f, 1.6f));
        }
    }
}

static int can_reach_place(const actor_t *a, const place_t *p)
{
    int m = a->prof.navmask;
    switch (p->type) {
    case PL_HOLLOW: return (m & (NAV_CLIMB | NAV_AIR)) != 0;
    case PL_PERCH:  return (m & (NAV_PERCH | NAV_AIR)) != 0;
    case PL_ENTRY: case PL_UNDER: case PL_TRUNK: case PL_EDGE: case PL_SHELTER: case PL_SETT: return (m & NAV_GROUND) != 0;
    case PL_PEEK:   return a->hidden;
    default:        return 0;
    }
}

static int find_place(world_t *w, actor_t *a, int typemask, int free_only, float maxdist)
{
    int best = -1;
    float bd = 1e9f;
    for (int i = 0; i < w->nplace; i++) {
        place_t *p = &w->place[i];
        if (!(typemask & (1 << p->type))) continue;
        if (free_only && p->occupant >= 0 && p->occupant != actor_index(w, a)) continue;
        if (!can_reach_place(a, p)) continue;
        float d = fabsf(p->x - a->x) + fabsf(p->y - a->y) * 0.5f + rng_range(&w->rng, 0, 25);
        if (d < bd && d < maxdist) { bd = d; best = i; }
    }
    return best;
}

static int trunk_of(world_t *w, int obj)
{
    for (int i = 0; i < w->nplace; i++)
        if (w->place[i].type == PL_TRUNK && w->place[i].obj == obj) return i;
    return -1;
}

static float screen_x(world_t *w, float margin)
{
    return rng_range(&w->rng, margin, (float)w->w - margin);
}

static float air_y(world_t *w)
{
    return rng_range(&w->rng, (float)w->h * 0.12f, (float)w->h * 0.65f);
}

/* ------------------------------------------------------------------ */
/* intent planning                                                      */
/* ------------------------------------------------------------------ */

/* --- paths ------------------------------------------------------------ */

static void push_path(actor_t *a, int path, float t, int z)
{
    step_t *s = plan_push(a, ST_PATH);
    if (s) { s->place = path; s->x = t; s->z = z; }
}

/* A climbing path whose start is on the ground (it can be climbed from the ground).
 * Main trunks (closer, with branches) have more weight than trees in the background. */
static float ground_climb_weight(world_t *w, actor_t *a, int i, float maxdist)
{
    navpath_t *p = &w->path[i];
    if (p->kind != PATH_CLIMB) return 0;
    if (fabsf(p->y[0] - world_ground(w, p->x[0])) > 6.0f) return 0;
    if (fabsf(p->x[0] - a->x) > maxdist) return 0;
    int links = 0;
    for (int k = 0; k < w->nlink; k++)
        if ((w->link[k].a == i && w->path[w->link[k].b].kind == PATH_WALK) ||
            (w->link[k].b == i && w->path[w->link[k].a].kind == PATH_WALK)) links++;
    return (p->z >= 85 ? 3.0f : 1.0f) * (1.0f + (float)links * 2.0f);
}

static int pick_ground_climb(world_t *w, actor_t *a, float maxdist)
{
    /* two passes (sum, then pick) instead of a buffer of weights: the number of paths has no cap */
    float wsum = 0;
    for (int i = 0; i < w->npath; i++) wsum += ground_climb_weight(w, a, i, maxdist);
    if (wsum <= 0) return -1;
    float r = rng_range(&w->rng, 0, wsum);
    for (int i = 0; i < w->npath; i++) {
        float wt = ground_climb_weight(w, a, i, maxdist);
        r -= wt;
        if (wt > 0 && r <= 0) return i;
    }
    return -1;
}

/* A link from path `path` to a path of kind want_kind (-1 = any). */
static int link_matches(const world_t *w, int i, int path, int want_kind)
{
    int o = w->link[i].a == path ? w->link[i].b : w->link[i].b == path ? w->link[i].a : -1;
    return o >= 0 && (want_kind < 0 || w->path[o].kind == want_kind);
}

static int pick_link_kind(world_t *w, int path, int want_kind, int *other, float *t_here, float *t_other)
{
    int n = 0;
    for (int i = 0; i < w->nlink; i++) n += link_matches(w, i, path, want_kind);
    if (!n) return -1;
    int k = rng_int(&w->rng, n), li = 0;
    for (int i = 0; i < w->nlink; i++)
        if (link_matches(w, i, path, want_kind) && k-- == 0) { li = i; break; }
    navlink_t *l = &w->link[li];
    if (l->a == path) { *other = l->b; *t_here = l->ta; *t_other = l->tb; }
    else { *other = l->a; *t_here = l->tb; *t_other = l->ta; }
    return 0;
}

static int pick_link(world_t *w, int path, int *other, float *t_here, float *t_other)
{
    return pick_link_kind(w, path, PATH_WALK, other, t_here, t_other);
}

/* Climb from the ground onto a path (move to the base, change depth). */
static void plan_mount(world_t *w, actor_t *a, int path, int run)
{
    navpath_t *p = &w->path[path];
    plan_ground_move(w, a, p->x[0], run, p->z);       /* from a front row it first walks back to the trunk */
    step_t *s = plan_push(a, ST_DEPTH);
    if (s) { s->z = p->z; s->dur = 0.3f; }
}

static void plan_dismount(world_t *w, actor_t *a, int path)
{
    push_path(a, path, 0.0f, w->path[path].z);
    step_t *s = plan_push(a, ST_DEPTH);
    if (s) { s->z = a->lane_z; s->dur = 0.3f; }
}

/* --- roosting: hollow (owl) / hanging under a branch (bat) --- */

/* Weight of place i as a roost for this creature: 0 = not usable, main trunks (closer) count three times. */
static int hollow_weight(world_t *w, actor_t *a, int i)
{
    place_t *p = &w->place[i];
    if (p->type != PL_HOLLOW || !p->has_eye) return 0;
    if (p->occupant >= 0 && p->occupant != actor_index(w, a)) return 0;
    if (p->ey < (float)w->h * 0.15f || p->ey > (float)w->h * 0.75f || p->ex < 4.0f || p->ex > (float)w->w - 4.0f) return 0;
    return p->obj >= 0 && w->obj[p->obj].z >= 85 ? 3 : 1;
}

static int free_hollow(world_t *w, actor_t *a)
{
    /* only hollows visible on screen; main trunks (closer) take priority */
    int n = 0;
    for (int i = 0; i < w->nplace; i++) n += hollow_weight(w, a, i);
    if (!n) return -1;
    int k = rng_int(&w->rng, n);
    for (int i = 0; i < w->nplace; i++)
        if ((k -= hollow_weight(w, a, i)) < 0) return i;
    return -1;
}

/* Is the spot on the hanging path free (no other creature within 6 px)? */
static int hang_spot_free(world_t *w, actor_t *a, int path, float t)
{
    for (int i = 0; i < w->nact; i++) {
        actor_t *o = &w->act[i];
        if (o == a || !o->alive || o->path != path) continue;
        if (fabsf(o->path_t - t) < 6.0f) return 0;
    }
    return 1;
}

static int hang_path_ok(const world_t *w, int i)
{
    const navpath_t *p = &w->path[i];
    return p->kind == PATH_HANG && p->y[0] > 4 && p->x[0] > 0 && p->x[0] < (float)w->w;
}

static int random_hang_path(world_t *w)
{
    int n = 0;
    for (int i = 0; i < w->npath; i++) n += hang_path_ok(w, i);
    if (!n) return -1;
    int k = rng_int(&w->rng, n);
    for (int i = 0; i < w->npath; i++)
        if (hang_path_ok(w, i) && k-- == 0) return i;
    return -1;
}

static int roost_available(world_t *w, actor_t *a)
{
    if (has_anim(a, A_HOLLOW) && free_hollow(w, a) >= 0) return 1;
    if (has_anim(a, A_HANG) && random_hang_path(w) >= 0) return 1;
    return 0;
}

/* How far the climbing pose reaches below the anchor (px): the head of a creature that climbs down head first,
 * the tail of one that climbs up. Climbing creatures must not go lower than ground - this, or the sprite
 * sinks into the ground. Larger of the "climb" / "climb_down" clips (0 = it does not climb). */
static float climb_depth(const actor_t *a)
{
    float depth = 0;
    int ids[2] = { a->prof.anim[A_CLIMB], a->prof.anim[A_CLIMB_DOWN] };
    for (int k = 0; k < 2; k++) {
        if (ids[k] < 0 || ids[k] >= a->spr->nclips || ids[k] == a->prof.anim[A_IDLE]) continue;
        const clip_t *c = &a->spr->clips[ids[k]];
        for (int i = 0; i < c->n; i++) {
            if (i > 0 && c->seq[i] == c->seq[i - 1]) continue;
            const frame_t *f = &a->spr->frames[c->seq[i]];
            for (int y = f->h - 1; y > f->ay + (int)depth; y--)
                for (int x = 0; x < f->w; x++)
                    if (f->px[y * f->w + x].a) { depth = (float)(y - f->ay); break; }
        }
    }
    return depth;
}

/* safe flight depth: in front of trunks and bushes, behind the foreground */
static int cruise_z(const world_t *w) { return w->ground_z + 14; }

/* A sett (badger burrow): where the anchor stands relative to the mouth, along the tunnel's direction:
 * diving in (the body slides into the ground in front of it), coming out head first (the body still in the
 * tunnel behind), digging (the claws at the face of the hole). Measured from the badger's dive / rise / burrow frames. */
#define SETT_DIVE_DX 10.0f
#define SETT_RISE_DX 5.0f
#define SETT_DIG_DX  14.0f
#define MAX_SETTS    2

/* Plays a clip of the shape by name, outside the logical animations (`once` clips stay on their last frame). */
static int play_clip(actor_t *a, const char *name)
{
    int c = sprite_clip_index(a->spr, name);
    if (c < 0) return 0;
    if (a->clip != c || a->clip_after) { a->clip = c; a->clip_after = 0; a->ct = 0; }
    a->anim = -1;
    return 1;
}

static int clip_done(const actor_t *a) { return a->ct >= clip_duration(&a->spr->clips[a->clip]); }

static int is_sett(const world_t *w, int oi) { return oi >= 0 && oi < w->nobj && strcmp(w->obj[oi].spr->name, "sett") == 0; }

/* A sett object with no entrance yet (digging was interrupted). */
static int sett_unfinished(const world_t *w, int oi)
{
    for (int i = 0; i < w->nplace; i++)
        if (w->place[i].type == PL_SETT && w->place[i].obj == oi) return 0;
    return 1;
}

/* Where to dig: an unfinished sett on the screen first, otherwise a new spot near the badger, away from other
 * setts, with room for the spoil heap behind it. 0 = nowhere (enough setts already). */
static int sett_spot(world_t *w, actor_t *a, float *mx, int *dir)
{
    int n = 0;
    for (int i = 0; i < w->nobj; i++) {
        if (!is_sett(w, i)) continue;
        n++;
        const object_t *o = &w->obj[i];
        if (sett_unfinished(w, i) && o->x > 30.0f && o->x < (float)w->w - 30.0f) {
            if (mx) *mx = o->x;
            if (dir) *dir = o->flip ? -1 : 1;
            return 1;
        }
    }
    if (n >= MAX_SETTS) return 0;
    for (int k = 0; k < 10; k++) {
        float x = clampf(a->x + rng_range(&w->rng, -80, 80), 60, (float)w->w - 60);
        int d = rng_chance(&w->rng, 0.5f) ? 1 : -1;
        if (x - (float)d * 50.0f < 4.0f || x - (float)d * 50.0f > (float)w->w - 4.0f) d = -d;
        int ok = 1;
        for (int i = 0; i < w->nobj && ok; i++)
            if (is_sett(w, i) && fabsf(w->obj[i].x - x) < 80.0f) ok = 0;
        /* nor where another badger is on its way to dig one (the sett appears only when it starts) */
        for (int i = 0; i < w->nact && ok; i++) {
            const actor_t *o = &w->act[i];
            if (o == a || !o->alive) continue;
            for (int k = o->step; k < o->nplan && ok; k++)
                if (o->plan[k].kind == ST_DIG && fabsf(o->plan[k].x - x) < 80.0f) ok = 0;
        }
        if (!ok) continue;
        if (mx) *mx = x;
        if (dir) *dir = d;
        return 1;
    }
    return 0;
}

/* A finished, free sett on the screen to bring bedding to (nearest), or -1. */
static int bedding_sett(world_t *w, actor_t *a)
{
    int best = -1;
    float bd = 220.0f;
    for (int i = 0; i < w->nplace; i++) {
        const place_t *p = &w->place[i];
        if (p->type != PL_SETT || (p->occupant >= 0 && p->occupant != actor_index(w, a))) continue;
        if (p->x < 40.0f || p->x > (float)w->w - 40.0f) continue;
        float d = fabsf(p->x - a->x);
        if (d < bd) { bd = d; best = i; }
    }
    return best;
}

/* A bird in the air that wants to keep still (look round, sleep, preen) first flies onto a free branch: its still
 * poses are perched ones (the owl's idle / look / sleep), played in mid-air it sat on nothing. Hanging bats and
 * hovering moths keep still in the air. 0 = not needed, 1 = the flight to a branch is planned, -1 = it would need
 * one but no branch is free. */
static int land_first(world_t *w, actor_t *a)
{
    if (a->nav != NAV_AIR || !(a->prof.navmask & NAV_PERCH) || has_anim(a, A_HANG)) return 0;
    int pi = find_place(w, a, 1 << PL_PERCH, 1, 4000);
    if (pi < 0) return -1;
    place_t *p = &w->place[pi];
    step_t *s = plan_push(a, ST_FLY);
    if (s) { s->x = p->x; s->y = p->y; s->z = p->z; s->place = pi; }
    return 1;
}

static void plan_hide(world_t *w, actor_t *a, int run)
{
    int mask = a->prof.homes & ((1 << PL_ENTRY) | (1 << PL_UNDER) | (1 << PL_HOLLOW) | (1 << PL_SETT));
    int pi = find_place(w, a, mask, 1, 400);
    if (pi < 0) {
        /* nowhere to hide -> off the screen (a leaper bolts with a few long leaps first) */
        float ex = a->x < (float)w->w / 2 ? -30.0f : (float)w->w + 30.0f;
        if (run && a->prof.bound_f[0] >= 0 && a->nav == NAV_GROUND) {
            step_t *b = plan_push(a, ST_BOUND);
            if (b) { b->x = a->x + sgnf(ex - a->x) * a->prof.bound_len * (float)rng_between(&w->rng, 2, 3); b->z = a->lane_z; }
        }
        plan_ground_move(w, a, ex, run, a->lane_z);
        plan_push(a, ST_DESPAWN);
        a->intent = IN_FLEE;
        return;
    }
    place_t *p = &w->place[pi];
    if (p->type == PL_HOLLOW) {
        if (a->nav == NAV_AIR || (a->prof.navmask & NAV_AIR)) {
            step_t *s = plan_push(a, ST_FLY);
            if (s) { s->x = p->x; s->y = p->y; s->z = p->z + 6; }
        } else if (p->path >= 0) {
            /* along the climbing path to the hollow */
            if (a->nav != NAV_CLIMB || a->path != p->path) plan_mount(w, a, p->path, run);
            push_path(a, p->path, p->path_t, w->path[p->path].z);
        } else {
            int tb = trunk_of(w, p->obj);
            if (tb < 0) return;
            if (a->nav != NAV_CLIMB) plan_ground_move(w, a, w->place[tb].climb_x, run, w->place[tb].z);
            step_t *s = plan_push(a, ST_CLIMB);
            if (s) { s->x = p->climb_x; s->y = p->y; s->z = w->place[tb].z; }
        }
    } else if (p->type == PL_SETT) {
        /* to the mouth, facing down the tunnel: it dives in nose first */
        plan_ground_move(w, a, p->x - (float)p->sub * SETT_DIVE_DX, run, p->z);
        step_t *f = plan_push(a, ST_FACE);
        if (f) f->x = p->x + (float)p->sub * 20.0f;
    } else {
        plan_ground_move(w, a, p->x, run, a->lane_z);
    }
    step_t *s = plan_push(a, ST_ENTER);
    if (s) s->place = pi;
    p->occupant = actor_index(w, a);
    if (p->type == PL_SETT) push_anim(a, A_IDLE, rng_range(&w->rng, 6.0f, 15.0f));   /* safe underground for a while */
}

static int can_fly(const actor_t *a) { return (a->prof.navmask & (NAV_AIR | NAV_PERCH)) != 0; }

/* A climber (squirrel) left standing on a branch: nav is NAV_PERCH there, but it must never be planned
 * like a flyer (a straight ST_FLY through the air). It walks back along the branch, over the link onto
 * the trunk and climbs down; after that it is an ordinary ground creature. */
static int stranded_on_branch(const actor_t *a) { return a->nav == NAV_PERCH && !can_fly(a); }

static void plan_descend(world_t *w, actor_t *a)
{
    if (a->path >= 0 && w->path[a->path].kind == PATH_WALK) {
        int other;
        float th, to;
        navpath_t *p = &w->path[a->path];
        if (pick_link_kind(w, a->path, PATH_CLIMB, &other, &th, &to) == 0) {
            push_path(a, a->path, th, p->z);
            push_path(a, other, to, w->path[other].z);
            plan_dismount(w, a, other);
            return;
        }
        push_path(a, a->path, 0.0f, p->z);      /* no trunk linked: at least to the start of the branch */
    }
    step_t *s = plan_push(a, ST_CLIMB);
    if (s) { s->x = a->x; s->y = world_ground(w, a->x); s->z = (int)a->zf; }
}

static void plan_leave(world_t *w, actor_t *a, int run)
{
    if (a->hidden) { plan_push(a, ST_DESPAWN); return; }
    if (a->nav == NAV_AIR || (a->nav == NAV_PERCH && can_fly(a))) {
        step_t *s = plan_push(a, ST_FLY);
        if (s) {
            s->x = rng_chance(&w->rng, 0.5f) ? -30.0f : (float)w->w + 30.0f;
            s->y = rng_range(&w->rng, -20.0f, (float)w->h * 0.4f);
            s->z = (int)a->zf;
        }
        plan_push(a, ST_DESPAWN);
        return;
    }
    if (a->nav == NAV_CLIMB && a->path >= 0) {
        navpath_t *np = &w->path[a->path];
        int up = np->y[np->n - 1] < 0 && rng_chance(&w->rng, 0.5f);   /* the end of the path is above the screen */
        if (up) {
            push_path(a, a->path, np->len, np->z);
        } else {
            plan_dismount(w, a, a->path);
            plan_ground_move(w, a, a->x < (float)w->w / 2 ? -30.0f : (float)w->w + 30.0f, run, a->lane_z);
        }
        plan_push(a, ST_DESPAWN);
        return;
    }
    if (a->nav == NAV_CLIMB) {
        step_t *s = plan_push(a, ST_CLIMB);
        if (s) { s->x = a->x; s->y = -30.0f; s->z = (int)a->zf; }
        plan_push(a, ST_DESPAWN);
        return;
    }
    float ex = (a->x < (float)w->w / 2) ^ rng_chance(&w->rng, 0.25f) ? -30.0f : (float)w->w + 30.0f;
    plan_ground_move(w, a, ex, run, a->lane_z);
    plan_push(a, ST_DESPAWN);
}

static int find_glow_target(world_t *w, actor_t *a)
{
    int best = -1;
    float bd = 1e9f;
    for (int i = 0; i < w->nact; i++) {
        actor_t *o = &w->act[i];
        if (o == a || !o->alive || o->hidden) continue;
        if (!sprite_has_tag(o->spr, "glow")) continue;
        float d = fabsf(o->x - a->x) + fabsf(o->y - a->y);
        if (d < bd) { bd = d; best = i; }
    }
    return best;
}

static int nearest_mover(world_t *w, actor_t *a, float maxd)
{
    int best = -1;
    float bd = maxd;
    for (int i = 0; i < w->nact; i++) {
        actor_t *o = &w->act[i];
        if (o == a || !o->alive || o->hidden) continue;
        float d = fabsf(o->x - a->x) + fabsf(o->y - a->y) * 0.7f;
        if (d < bd) { bd = d; best = i; }
    }
    return best;
}

/* Depth of the ground row t (0 = standard lane … 1 = the front row). With a wide --grass-zspread the front row
 * is further forward: the creatures use the whole ground, down to the bottom edge. */
static int lane_depth(const world_t *w, float t)
{
    return w->ground_z + (int)lroundf(t * ((float)(w->fg_z + 6 - w->ground_z) + 60.0f * w->ext_frac));
}

/* Ground rows span from the standard lane (ground_z, where trunks can be climbed)
 * to just in front of the middle undergrowth band (fg_z + 6). */
int actor_pick_lane(world_t *w, const profile_t *p)
{
    float t;
    if (rng_chance(&w->rng, 0.12f)) t = p->lane + rng_range(&w->rng, -0.55f, 0.55f);   /* now and then far from its usual row */
    else t = p->lane + (rng_float(&w->rng) + rng_float(&w->rng) - 1.0f) * 0.3f;
    t = clampf(t, -0.15f, 1.0f);
    return lane_depth(w, t);
}

/* How far a creature at x can see, 1 = clear air; thick fog cuts it to ~a third. */
static float sight_at(const world_t *w, float x) { return 1.0f - 0.65f * weather_at(w, WX_FOG, x); }

/* Nearest creature this one chases out of curiosity (on the ground, visible). */
static int chase_target(world_t *w, actor_t *a, float maxd)
{
    if (!a->prof.chases[0]) return -1;
    int best = -1;
    /* in fog it notices them only much closer */
    float bd = fminf(maxd, fmaxf(40.0f, maxd * (1.0f - 0.85f * weather_at(w, WX_FOG, a->x))));
    char key[NF_NAME + 2];
    for (int i = 0; i < w->nact; i++) {
        actor_t *o = &w->act[i];
        if (o == a || !o->alive || o->hidden || o->nav != NAV_GROUND) continue;
        snprintf(key, sizeof key, " %s ", o->spr->name);
        if (!strstr(a->prof.chases, key)) continue;
        float d = fabsf(o->x - a->x);
        if (d < bd) { bd = d; best = i; }
    }
    return best;
}

/* Prey of a bird of prey: the nearest creature from its `hunts` list that is out in the open on
 * the ground, on screen, and that nobody else is stooping on. */
static int hunt_target(world_t *w, actor_t *a)
{
    if (!a->prof.hunts[0]) return -1;
    int best = -1;
    float bd = 1e9f;
    char key[NF_NAME + 2];
    for (int i = 0; i < w->nact; i++) {
        actor_t *o = &w->act[i];
        if (o == a || !o->alive || o->hidden || o->nav != NAV_GROUND) continue;
        if (o->x < 12.0f || o->x > (float)w->w - 12.0f) continue;
        snprintf(key, sizeof key, " %s ", o->spr->name);
        if (!strstr(a->prof.hunts, key)) continue;
        /* in fog it hunts by ear: only prey that rustles (moves, digs, eats), and not too far */
        if (weather_at(w, WX_FOG, o->x) > 0.3f &&
            (!(o->anim == A_MOVE || o->anim == A_RUN || o->anim == A_EAT || o->anim == A_SNIFF) ||
             fabsf(o->x - a->x) > 140.0f)) continue;
        int taken = 0;
        for (int k = 0; k < w->nact; k++)
            if (k != i && w->act[k].alive && w->act[k].intent == IN_HUNT && w->act[k].target == i) taken = 1;
        if (taken) continue;
        float d = fabsf(o->x - a->x) + fabsf(o->y - a->y) * 0.5f + rng_range(&w->rng, 0.0f, 40.0f);   /* not always the very nearest */
        if (d < bd) { bd = d; best = i; }
    }
    return best;
}

/* A shelter (under big leaves) that this creature may take: free, or held by someone who is no longer
 * sheltering there (a reservation left behind by an interrupted plan). */
static int shelter_free(const world_t *w, const actor_t *a, const place_t *p)
{
    if (p->occupant < 0 || p->occupant == (int)(a - w->act)) return 1;
    const actor_t *o = &w->act[p->occupant];
    return !o->alive || o->intent != IN_SHELTER;
}

static int find_shelter(world_t *w, actor_t *a, float maxdist)
{
    int best = -1;
    float bd = maxdist;
    for (int i = 0; i < w->nplace; i++) {
        place_t *p = &w->place[i];
        if (p->type != PL_SHELTER || !shelter_free(w, a, p)) continue;
        float d = fabsf(p->x - a->x);
        if (d < bd) { bd = d; best = i; }
    }
    return best;
}

/* Creatures on the ground close to this one (they make a playful animal happy). */
static int crowd_around(world_t *w, actor_t *a, float radius, float *cx)
{
    int n = 0;
    float sum = 0;
    for (int i = 0; i < w->nact; i++) {
        actor_t *o = &w->act[i];
        if (o == a || !o->alive || o->hidden || o->nav != NAV_GROUND) continue;
        if (fabsf(o->x - a->x) > radius) continue;
        n++;
        sum += o->x;
    }
    if (n && cx) *cx = sum / (float)n;
    return n;
}

/* Distance to the nearest visible member of the same species (1e9 = alone). */
static float pack_distance(world_t *w, actor_t *a)
{
    float bd = 1e9f;
    for (int i = 0; i < w->nact; i++) {
        actor_t *o = &w->act[i];
        if (o == a || !o->alive || o->hidden || o->spr != a->spr) continue;
        bd = fminf(bd, fabsf(o->x - a->x));
    }
    return bd;
}

/* A pack animal's call (dhole: a whistle). The others of its species on the screen hear it: each turns to it with its
 * ears up, then comes over (running when it is far), sniffs it and stays a moment; a sleeping one may only lift its
 * head. When none is on the screen, now and then a member of the pack answers from beyond the edge and comes
 * running. For every other creature the call is a sound to turn to. */
static void pack_answer(world_t *w, actor_t *a)
{
    int ai = actor_index(w, a), came = 0, kin = 0, seen = 0;
    world_stimulus(w, a->x, a->y - 6.0f, 120.0f, ST_NOISE, 0.25f, 1.0f, ai);
    for (int i = 0; i < w->nact; i++) {
        actor_t *o = &w->act[i];
        if (i == ai || !o->alive || o->spr != a->spr) continue;
        kin++;
        if (o->hidden || o->scripted || o->nav != NAV_GROUND) continue;
        seen++;
        if (o->fear > 0.4f || o->intent == IN_FLEE || o->intent == IN_HIDE || o->intent == IN_SHELTER ||
            o->intent == IN_CALL || o->intent == IN_CHASE)
            continue;
        if (o->intent == IN_REST && rng_chance(&w->rng, 0.5f)) {
            /* asleep: it only lifts its head towards the call, then sleeps on */
            step_t st[2];
            memset(st, 0, sizeof st);
            st[0].kind = ST_FACE; st[0].x = a->x; st[0].place = -1;
            st[1].kind = ST_ANIM; st[1].anim = A_LOOK; st[1].dur = rng_range(&w->rng, 1.0f, 2.0f); st[1].place = -1;
            plan_interrupt(o, st, 2);
            continue;
        }
        plan_clear(o);
        o->intent = IN_FOLLOW;
        o->intent_age = 0;
        o->target = ai;
        step_t *s = plan_push(o, ST_FACE);
        if (s) s->x = a->x;
        push_anim(o, A_ALERT, rng_range(&w->rng, 0.5f, 1.3f));
        float d = fabsf(a->x - o->x);
        /* each one a little further out and in another row than the one before, not all in one heap */
        float tx = clampf(a->x + (o->x < a->x ? -1.0f : 1.0f) * (rng_range(&w->rng, 11, 15) + (float)came * 12.0f),
                          8, (float)w->w - 8);
        o->lane_z = a->lane_z + (came % 2 ? -1 : 1) * rng_between(&w->rng, 2, 5);
        plan_ground_move(w, o, tx, d > 60.0f, o->lane_z);
        s = plan_push(o, ST_FACE);
        if (s) s->x = a->x;
        push_anim(o, A_SNIFF, rng_range(&w->rng, 1.0f, 2.0f));
        push_anim(o, rng_chance(&w->rng, 0.5f) ? A_PLAY : A_IDLE, rng_range(&w->rng, 1.5f, 3.0f));
        came++;
    }
    if (!seen && kin + 1 < a->prof.pack && rng_chance(&w->rng, 0.45f)) {
        /* an answer from the forest: one comes running in from an edge */
        int side = rng_chance(&w->rng, 0.5f);
        int lane = a->lane_z + rng_between(&w->rng, -3, 3);
        int i = actor_spawn(w, a->spr->name, side ? (float)w->w + 14.0f : -14.0f, 0, NAV_GROUND, lane);
        if (i >= 0) {
            actor_t *o = &w->act[i];
            o->intent = IN_FOLLOW;
            o->target = ai;
            float tx = clampf(a->x + (side ? 1.0f : -1.0f) * rng_range(&w->rng, 10, 18), 8, (float)w->w - 8);
            plan_ground_move(w, o, tx, 1, lane);
            step_t *s = plan_push(o, ST_FACE);
            if (s) s->x = a->x;
            push_anim(o, A_SNIFF, rng_range(&w->rng, 1.0f, 2.0f));
            push_anim(o, A_PLAY, rng_range(&w->rng, 1.5f, 3.0f));
            came++;
        }
    }
    world_log(w, "%s#%u calls the pack, %d come%s", a->spr->name, a->id, came, came == 1 ? "s" : "");
}

/* A member of the pack asleep (resting) on the screen within maxd px - the nearest - or -1. */
static int heap_sleeper(world_t *w, actor_t *a, float maxd)
{
    int best = -1;
    float bd = maxd;
    for (int i = 0; i < w->nact; i++) {
        actor_t *o = &w->act[i];
        if (o == a || !o->alive || o->hidden || o->scripted || o->spr != a->spr || o->nav != NAV_GROUND) continue;
        if (o->intent != IN_REST || o->x < 10.0f || o->x > (float)w->w - 10.0f) continue;
        float d = fabsf(o->x - a->x);
        if (d < bd) { bd = d; best = i; }
    }
    return best;
}

/* How many are already lying in the heap round o (o included). */
static int heap_size(world_t *w, actor_t *o)
{
    int n = 0;
    for (int i = 0; i < w->nact; i++) {
        actor_t *m = &w->act[i];
        if (m->alive && !m->hidden && m->spr == o->spr && m->intent == IN_REST && fabsf(m->x - o->x) < 40.0f) n++;
    }
    return n;
}

static void plan_intent(world_t *w, actor_t *a, int in)
{
    plan_clear(a);
    a->intent = in;
    a->intent_age = 0;
    int stranded = stranded_on_branch(a);
    if (stranded) plan_descend(w, a);                   /* first back down, then whatever it wants to do */
    int ground = a->nav == NAV_GROUND || stranded;
    int air = a->nav == NAV_AIR || (a->nav == NAV_PERCH && !stranded);
    step_t *s;

    switch (in) {
    case IN_WANDER:
        if (air) {
            s = plan_push(a, ST_FLY);
            if (s) { s->x = screen_x(w, 10); s->y = air_y(w); s->z = (int)a->zf; }
            /* a moment of hovering - not for a bird whose idle is a perched pose (it would sit on the air) */
            if (a->prof.anim[A_IDLE] != a->prof.anim[A_MOVE] && !((a->prof.navmask & NAV_PERCH) && !has_anim(a, A_HANG)))
                push_anim(a, A_IDLE, rng_range(&w->rng, 0.5f, 2.0f));
        } else if (a->nav == NAV_CLIMB) {
            s = plan_push(a, ST_CLIMB);
            if (s) { s->x = a->x; s->y = world_ground(w, a->x); s->z = (int)a->zf; }
        } else {
            float tx = clampf(a->x + rng_range(&w->rng, -70, 70), 12, (float)w->w - 12);
            if (rng_chance(&w->rng, 0.35f)) a->lane_z = actor_pick_lane(w, &a->prof);
            plan_ground_move(w, a, tx, 0, a->lane_z);
            push_anim(a, A_IDLE, rng_range(&w->rng, 1.0f, 3.0f));
        }
        break;
    case IN_HOVER:
        s = plan_push(a, ST_FLY);
        if (s) {
            s->x = clampf(a->x + rng_range(&w->rng, -25, 25), 4, (float)w->w - 4);
            s->y = clampf(a->y + rng_range(&w->rng, -12, 12), 6, world_ground(w, a->x) - 6);
            s->z = (int)a->zf;
        }
        break;
    case IN_FORAGE: {
        if (a->prof.roots && ground && rng_chance(&w->rng, 0.65f)) {
            /* a rooting trail: to a spot, then ploughing slowly along a line with the snout down */
            float sx = clampf(a->x + rng_range(&w->rng, -40, 40), 16, (float)w->w - 16);
            float dir = rng_chance(&w->rng, 0.5f) ? -1.0f : 1.0f;
            if ((dir > 0 && sx > (float)w->w - 70.0f) || (dir < 0 && sx < 70.0f)) dir = -dir;
            if (rng_chance(&w->rng, 0.3f)) a->lane_z = actor_pick_lane(w, &a->prof);
            plan_ground_move(w, a, sx, 0, a->lane_z);
            s = plan_push(a, ST_ROOT);
            if (s) {
                s->x = clampf(sx + dir * rng_range(&w->rng, 30, 70), 16, (float)w->w - 16);
                s->y = rng_range(&w->rng, 5.0f, 8.0f);
                s->z = a->lane_z + rng_between(&w->rng, -3, 3);
            }
            if (rng_chance(&w->rng, 0.5f)) push_anim(a, A_LOOK, rng_range(&w->rng, 1.0f, 2.5f));
            a->hunger = fmaxf(0, a->hunger - 0.5f);
            break;
        }
        float tx = clampf(a->x + rng_range(&w->rng, -60, 60), 12, (float)w->w - 12);
        if (ground && rng_chance(&w->rng, 0.3f)) a->lane_z = actor_pick_lane(w, &a->prof);
        plan_ground_move(w, a, tx, 0, a->lane_z);
        push_anim(a, A_SNIFF, rng_range(&w->rng, 0.8f, 1.8f));
        push_anim(a, A_EAT, rng_range(&w->rng, 2.5f, 6.0f));
        if (rng_chance(&w->rng, 0.5f)) push_anim(a, A_LOOK, rng_range(&w->rng, 1.0f, 2.5f));
        a->hunger = fmaxf(0, a->hunger - 0.5f);
        break;
    }
    case IN_SNIFF:
        push_anim(a, A_SNIFF, rng_range(&w->rng, 1.5f, 3.5f));
        break;
    case IN_LOOK:
        if (land_first(w, a) < 0) { plan_intent(w, a, IN_WANDER); return; }
        s = plan_push(a, ST_FACE);
        if (s) s->x = a->x + rng_range(&w->rng, -10, 10);
        push_anim(a, A_LOOK, rng_range(&w->rng, 1.5f, 4.0f));
        if (rng_chance(&w->rng, 0.4f)) push_anim(a, A_ALERT, rng_range(&w->rng, 1.0f, 2.5f));
        break;
    case IN_GROOM:
        if (land_first(w, a) < 0) { plan_intent(w, a, IN_WANDER); return; }
        if (ground && has_anim(a, A_ROLL) && rng_chance(&w->rng, 0.35f)) {
            /* it smells something on the ground and rolls in it: lies down, onto its back, legs up, wriggles; getting
             * up it shakes itself off (in the clip's `_out`) */
            push_anim(a, A_SNIFF, rng_range(&w->rng, 1.0f, 2.0f));
            push_anim(a, A_ROLL, rng_range(&w->rng, 3.0f, 5.5f));
            push_anim(a, A_IDLE, rng_range(&w->rng, 1.0f, 2.0f));
            world_log(w, "%s#%u rolls on its back", a->spr->name, a->id);
            break;
        }
        push_anim(a, A_GROOM, rng_range(&w->rng, 2.0f, 4.5f));
        break;
    case IN_REST:
        if (land_first(w, a) < 0) { plan_intent(w, a, IN_ROOST); return; }   /* no free branch: a hollow, or flies on */
        if (a->prof.pack && ground) {
            /* a pack sleeps in a heap: it goes to the nearest one asleep and lies down close beside it, the next one
             * on the other side, a little further out and in front of / behind the others (curled up or on its side) */
            int t = heap_sleeper(w, a, 260.0f);
            if (t >= 0) {
                actor_t *o = &w->act[t];
                int n = heap_size(w, o);
                float side = (n % 2 ? -1.0f : 1.0f) * (rng_chance(&w->rng, 0.5f) ? 1.0f : -1.0f);
                float tx = o->x + side * (rng_range(&w->rng, 8.0f, 12.0f) + (float)(n / 2) * 9.0f);
                if (tx < 12.0f || tx > (float)w->w - 12.0f) tx = o->x - (tx - o->x);
                a->lane_z = o->lane_z + (n % 2 ? -1 : 1) * rng_between(&w->rng, 2, 4);
                plan_ground_move(w, a, tx, 0, a->lane_z);
                s = plan_push(a, ST_FACE);
                if (s) s->x = tx + (rng_chance(&w->rng, 0.5f) ? -5.0f : 5.0f);
                push_anim(a, A_HEAP, rng_range(&w->rng, a->prof.rest_min, a->prof.rest_max) * 1.4f);
                a->fatigue = 0;
                world_log(w, "%s#%u lies down by %s#%u (%d in the heap)", a->spr->name, a->id, o->spr->name, o->id, n + 1);
                break;
            }
            push_anim(a, rng_chance(&w->rng, 0.6f) ? A_HEAP : A_REST, rng_range(&w->rng, a->prof.rest_min, a->prof.rest_max));
            a->fatigue = 0;
            break;
        }
        push_anim(a, A_REST, rng_range(&w->rng, a->prof.rest_min, a->prof.rest_max));
        a->fatigue = 0;
        break;
    case IN_HIDE:
        plan_hide(w, a, a->fear > 0.5f);
        break;
    case IN_PEEK: {
        /* peek out of its hideout: from a bush through an opening, from a hollow directly */
        place_t *home = a->place >= 0 ? &w->place[a->place] : NULL;
        int pi = -1;
        if (home && (home->type == PL_HOLLOW || home->type == PL_UNDER || home->type == PL_SETT)) pi = a->place;
        else if (home) {
            int cands[8], n = 0;
            for (int i = 0; i < w->nplace && n < 8; i++)
                if (w->place[i].type == PL_PEEK && w->place[i].obj == home->obj) cands[n++] = i;
            if (n) pi = cands[rng_int(&w->rng, n)];
        }
        if (pi < 0) { push_anim(a, A_IDLE, 1.0f); break; }
        s = plan_push(a, ST_PEEK);
        if (s) { s->place = pi; s->dur = rng_range(&w->rng, 3.0f, 8.0f); }
        break;
    }
    case IN_WATCH: {
        place_t *home = a->place >= 0 ? &w->place[a->place] : NULL;
        int pi = home ? a->place : -1;
        if (home && home->type == PL_ENTRY) {
            int cands[8], n = 0;
            for (int i = 0; i < w->nplace && n < 8; i++)
                if (w->place[i].type == PL_PEEK && w->place[i].obj == home->obj) cands[n++] = i;
            if (n) pi = cands[rng_int(&w->rng, n)];
        }
        if (pi < 0) { plan_push(a, ST_DESPAWN); break; }
        s = plan_push(a, ST_PEEK);
        if (s) { s->place = pi; s->dur = rng_range(&w->rng, 5.0f, 14.0f); s->anim = A_LOOK; }
        break;
    }
    case IN_EMERGE: {
        place_t *p = &w->place[a->place];
        s = plan_push(a, ST_EXIT);
        if (s) s->place = a->place;
        if (p->type == PL_HOLLOW && p->path >= 0) {
            s = plan_push(a, ST_DEPTH);
            if (s) { s->z = w->path[p->path].z; s->dur = 0.6f; }
            push_anim(a, A_LOOK, rng_range(&w->rng, 1.0f, 2.5f));
            /* sometimes first higher up or onto a branch, then down */
            int other;
            float th, to;
            if (rng_chance(&w->rng, 0.4f) && pick_link(w, p->path, &other, &th, &to) == 0) {
                push_path(a, p->path, th, w->path[p->path].z);
                push_path(a, other, to, w->path[other].z);
                push_path(a, other, rng_range(&w->rng, 0, w->path[other].len), w->path[other].z);
                push_anim(a, A_LOOK, rng_range(&w->rng, 1.0f, 3.0f));
                push_path(a, other, to, w->path[other].z);
                push_path(a, p->path, th, w->path[p->path].z);
            }
            plan_dismount(w, a, p->path);
        } else if (p->type == PL_HOLLOW) {
            int tb = trunk_of(w, p->obj);
            int tz = tb >= 0 ? w->place[tb].z : (int)p->z + 8;
            s = plan_push(a, ST_DEPTH);
            if (s) { s->z = tz; s->dur = 0.6f; }
            push_anim(a, A_LOOK, rng_range(&w->rng, 1.0f, 2.5f));
            s = plan_push(a, ST_CLIMB);
            if (s) { s->x = p->climb_x; s->y = world_ground(w, p->climb_x); s->z = tz; }
        } else {
            float out = rng_range(&w->rng, 14, 34) * (rng_chance(&w->rng, 0.5f) ? -1.0f : 1.0f);
            s = plan_push(a, ST_MOVE);
            if (s) { s->x = clampf(p->x + out, 8, (float)w->w - 8); s->z = a->lane_z; }
            push_anim(a, A_LOOK, rng_range(&w->rng, 0.8f, 2.0f));
        }
        break;
    }
    case IN_DIG: {
        /* a new sett (or carrying on with an unfinished one): to the spot, a sniff, then digging; when it is
         * done it often goes straight in */
        float mx;
        int dir;
        if (!ground || !sett_spot(w, a, &mx, &dir)) { push_anim(a, A_LOOK, 1.0f); break; }
        plan_ground_move(w, a, mx - (float)dir * SETT_DIG_DX, 0, a->lane_z);
        s = plan_push(a, ST_FACE);
        if (s) s->x = mx + (float)dir * 20.0f;
        push_anim(a, A_SNIFF, rng_range(&w->rng, 1.0f, 2.5f));
        s = plan_push(a, ST_DIG);
        if (s) { s->x = mx; s->z = dir; s->dur = rng_range(&w->rng, 30.0f, 50.0f); }
        if (rng_chance(&w->rng, 0.6f)) {
            plan_push(a, ST_ENTER);                     /* the place is filled in when the sett is finished */
            push_anim(a, A_IDLE, rng_range(&w->rng, 10.0f, 30.0f));      /* (hidden) a nap in the new sett */
        } else {
            push_anim(a, A_LOOK, rng_range(&w->rng, 1.5f, 3.0f));
            push_anim(a, A_GROOM, rng_range(&w->rng, 2.0f, 4.0f));
        }
        break;
    }
    case IN_BEDDING: {
        /* bedding for the sett: to a spot on the heap's side, facing away from the mouth, rake dry grass and leaves
         * together, then shuffle backwards with the bundle under the chin and take it down rump first */
        int pi = ground ? bedding_sett(w, a) : -1;
        if (pi < 0) { push_anim(a, A_LOOK, 1.0f); break; }
        place_t *p = &w->place[pi];
        float gx = clampf(p->x - (float)p->sub * rng_range(&w->rng, 40, 75), 15, (float)w->w - 15);
        if (fabsf(gx - p->x) < 25.0f) { push_anim(a, A_LOOK, 1.0f); break; }
        plan_ground_move(w, a, gx, 0, p->z);
        s = plan_push(a, ST_FACE);
        if (s) s->x = gx - (float)p->sub * 20.0f;
        s = plan_push(a, ST_BEDDING);
        if (s) { s->place = pi; s->x = gx; s->dur = rng_range(&w->rng, 4.0f, 8.0f); }
        push_anim(a, A_IDLE, rng_range(&w->rng, 10.0f, 30.0f));          /* (hidden) asleep on the new bedding */
        p->occupant = actor_index(w, a);
        break;
    }
    case IN_CALL: {
        /* pack: it stops and whistles for the others, then listens; alone and unanswered it calls once more the
         * other way, then waits a little for them */
        if (!ground) { plan_intent(w, a, IN_WANDER); return; }
        float out = (rng_chance(&w->rng, 0.5f) ? -1.0f : 1.0f) * 10.0f;
        s = plan_push(a, ST_FACE);
        if (s) s->x = a->x + out;
        s = plan_push(a, ST_CALL);
        if (s) s->dur = rng_range(&w->rng, 2.0f, 3.0f);
        push_anim(a, A_LOOK, rng_range(&w->rng, 2.0f, 3.5f));
        if (pack_distance(w, a) >= 1e8f && rng_chance(&w->rng, 0.5f)) {
            s = plan_push(a, ST_FACE);
            if (s) s->x = a->x - out;
            s = plan_push(a, ST_CALL);
            if (s) s->dur = rng_range(&w->rng, 2.0f, 3.0f);
            push_anim(a, A_LOOK, rng_range(&w->rng, 1.5f, 3.0f));
        }
        push_anim(a, A_IDLE, rng_range(&w->rng, 2.0f, 4.0f));
        break;
    }
    case IN_LEAVE:
        plan_leave(w, a, 0);
        break;
    case IN_FLEE:
        plan_leave(w, a, 1);
        break;
    case IN_VANISH:
        if (!a->hidden && sprite_clip_index(a->spr, "vanish") >= 0) push_anim(a, A_VANISH, -1.0f);
        if (a->prof.burrow && a->fear < 0.4f && rng_chance(&w->rng, 0.7f)) {
            /* mole: digs on underground and surfaces a bit further, leaving a trail of molehills */
            s = plan_push(a, ST_TUNNEL);
            if (s) {
                /* far and varied: usually 25-110 px away, now and then a short hop or most of the screen;
                 * the surfacing row (depth) is random across the whole ground band */
                float u = rng_float(&w->rng);
                float dist = u < 0.15f ? rng_range(&w->rng, 10, 25) : u < 0.85f ? rng_range(&w->rng, 25, 110)
                                                                              : rng_range(&w->rng, 110, (float)w->w * 0.7f);
                float dir = rng_chance(&w->rng, 0.5f) ? 1.0f : -1.0f;
                if (a->x + dir * dist < 8 || a->x + dir * dist > (float)w->w - 8) dir = -dir;
                s->x = clampf(a->x + dir * dist, 8, (float)w->w - 8);
                float t = rng_chance(&w->rng, 0.7f) ? rng_range(&w->rng, 0.0f, 1.0f) : -1.0f;
                s->z = t < 0 ? actor_pick_lane(w, &a->prof)
                             : lane_depth(w, t);
            }
            push_anim(a, A_APPEAR, -1.0f);
            push_anim(a, A_SNIFF, rng_range(&w->rng, 1.0f, 3.0f));
            break;
        }
        plan_push(a, ST_DESPAWN);
        break;
    case IN_CLIMB: {
        /* pick a climbing path from the ground and one of the options:
         *  up and away · onto a branch (link) and back · into a hollow · a bit up, look around, down */
        int pc = pick_ground_climb(w, a, 600);
        if (pc < 0) { push_anim(a, A_LOOK, 1.5f); break; }
        navpath_t *p = &w->path[pc];
        plan_mount(w, a, pc, 0);
        int other;
        float th, to;
        int hollow = -1;
        for (int i = 0; i < w->nplace; i++)
            if (w->place[i].type == PL_HOLLOW && w->place[i].path == pc && w->place[i].occupant < 0) hollow = i;
        int r = rng_int(&w->rng, 10);
        if (r < 6 && pick_link(w, pc, &other, &th, &to) == 0) {
            navpath_t *o = &w->path[other];
            float far_t = to < o->len * 0.5f ? rng_range(&w->rng, o->len * 0.5f, o->len) : rng_range(&w->rng, 0, o->len * 0.5f);
            push_path(a, pc, th, p->z);
            push_path(a, other, to, o->z);
            push_path(a, other, far_t, o->z);
            push_anim(a, rng_chance(&w->rng, 0.5f) ? A_EAT : A_LOOK, rng_range(&w->rng, 1.5f, 4.0f));
            if (rng_chance(&w->rng, 0.3f)) push_anim(a, A_GROOM, rng_range(&w->rng, 1.0f, 2.5f));
            if (has_anim(a, A_REST) && rng_chance(&w->rng, 0.3f + a->fatigue * 0.6f)) {
                /* a long rest out on the branch (the marten lies along it, legs and tail hanging) */
                push_anim(a, A_REST, rng_range(&w->rng, a->prof.rest_min, a->prof.rest_max) * 1.5f);
                a->fatigue = 0;
            }
            push_path(a, other, to, o->z);
            push_path(a, pc, th, p->z);
            plan_dismount(w, a, pc);
        } else if (r < 8 && hollow >= 0) {
            push_path(a, pc, w->place[hollow].path_t, p->z);
            step_t *e = plan_push(a, ST_ENTER);
            if (e) e->place = hollow;
            w->place[hollow].occupant = actor_index(w, a);
        } else if (r < 9) {
            push_path(a, pc, rng_range(&w->rng, p->len * 0.2f, p->len * 0.7f), p->z);
            push_anim(a, A_LOOK, rng_range(&w->rng, 1.0f, 3.0f));
            plan_dismount(w, a, pc);
        } else {
            push_path(a, pc, p->len, p->z);
            plan_push(a, ST_DESPAWN);
        }
        break;
    }
    case IN_PERCH: {
        int pi = find_place(w, a, 1 << PL_PERCH, 1, 2000);
        if (pi < 0) { plan_intent(w, a, IN_WANDER); return; }
        place_t *p = &w->place[pi];
        s = plan_push(a, ST_FLY);
        if (s) { s->x = p->x; s->y = p->y; s->z = p->z; s->place = pi; }
        push_anim(a, A_IDLE, rng_range(&w->rng, 6.0f, 18.0f));
        break;
    }
    case IN_FOLLOW: {
        if (ground) {
            /* pack: catch up with the nearest member of the same species, then hang around it */
            int t = -1;
            float bd = 1e9f;
            for (int i = 0; i < w->nact; i++) {
                actor_t *o = &w->act[i];
                if (o == a || !o->alive || o->hidden || o->spr != a->spr) continue;
                float d = fabsf(o->x - a->x);
                if (d < bd) { bd = d; t = i; }
            }
            if (t < 0) { plan_intent(w, a, IN_WANDER); return; }
            a->target = t;
            actor_t *o = &w->act[t];
            float tx = clampf(o->x + (a->x < o->x ? -1.0f : 1.0f) * rng_range(&w->rng, 8, 18), 8, (float)w->w - 8);
            if (rng_chance(&w->rng, 0.5f)) a->lane_z = o->lane_z + rng_between(&w->rng, -4, 4);
            plan_ground_move(w, a, tx, bd > 50, a->lane_z);
            s = plan_push(a, ST_FACE);
            if (s) s->x = o->x;
            push_anim(a, rng_chance(&w->rng, 0.5f) ? A_PLAY : A_SNIFF, rng_range(&w->rng, 1.5f, 3.5f));
            if (rng_chance(&w->rng, 0.4f)) push_anim(a, A_IDLE, rng_range(&w->rng, 2.0f, 5.0f));
            break;
        }
        int t = a->prof.attracted_glow ? find_glow_target(w, a) : nearest_mover(w, a, 200);
        if (t < 0) { plan_intent(w, a, air ? IN_HOVER : IN_WANDER); return; }
        a->target = t;
        s = plan_push(a, ST_FLY);
        if (s) {
            s->x = w->act[t].x + rng_range(&w->rng, -8, 8);
            s->y = w->act[t].y + rng_range(&w->rng, -6, 6);
            s->z = (int)a->zf;
        }
        break;
    }
    case IN_ROOST: {
        int h = has_anim(a, A_HOLLOW) ? free_hollow(w, a) : -1;
        if (h >= 0) {
            /* owl: flies to the opening (at a safe depth), slips in, the eyes glow, occasionally pokes its head out */
            place_t *p = &w->place[h];
            p->occupant = actor_index(w, a);
            s = plan_push(a, ST_FLY);
            if (s) { s->x = p->ex; s->y = p->ey; s->z = cruise_z(w); }
            s = plan_push(a, ST_HOLLOW);
            if (s) { s->place = h; s->dur = rng_range(&w->rng, 15.0f, 50.0f); }
            s = plan_push(a, ST_FLY);
            if (s) { s->x = screen_x(w, 10); s->y = air_y(w); s->z = cruise_z(w); }
            break;
        }
        int hp = has_anim(a, A_HANG) ? random_hang_path(w) : -1;
        if (hp >= 0) {
            /* bat: flies under a branch, flips over, hangs head down */
            navpath_t *p = &w->path[hp];
            float t = 0, x, y;
            int ok = 0;
            for (int tries = 0; tries < 8 && !ok; tries++) {
                t = rng_range(&w->rng, 2.0f, fmaxf(2.5f, p->len - 2.0f));
                ok = hang_spot_free(w, a, hp, t);
            }
            if (!ok) { plan_intent(w, a, IN_WANDER); return; }
            a->path = hp;               /* reserve the spot on the branch */
            a->path_t = t;
            path_point(p, t, &x, &y);
            s = plan_push(a, ST_FLY);
            if (s) { s->x = x; s->y = y + 4.0f; s->z = p->z; }
            s = plan_push(a, ST_HANG);
            if (s) { s->place = hp; s->x = t; s->dur = rng_range(&w->rng, 10.0f, 35.0f); }
            s = plan_push(a, ST_FLY);
            if (s) { s->x = screen_x(w, 10); s->y = air_y(w); s->z = cruise_z(w); }
            break;
        }
        plan_intent(w, a, IN_WANDER);
        return;
    }
    case IN_PASS: {
        float ex = a->x < (float)w->w / 2 ? (float)w->w + 60.0f : -60.0f;
        s = plan_push(a, ST_MOVE);
        if (s) { s->x = ex; s->z = a->lane_z; }
        plan_push(a, ST_DESPAWN);
        break;
    }
    case IN_CHASE: {
        /* curiosity, not hunting: a short sprint after a small creature, then a playful pounce */
        int t = chase_target(w, a, (float)w->w);        /* anything in sight, even across the screen */
        if (t < 0) { plan_intent(w, a, IN_WANDER); return; }
        a->target = t;
        s = plan_push(a, ST_FACE);
        if (s) s->x = w->act[t].x;
        world_log(w, "%s#%u eyes %s#%u", a->spr->name, a->id, w->act[t].spr->name, w->act[t].id);
        push_anim(a, A_ALERT, rng_range(&w->rng, 0.6f, 1.4f));
        s = plan_push(a, ST_CHASE);
        if (s) { s->place = t; s->dur = clampf(3.0f + fabsf(w->act[t].x - a->x) / 30.0f, 3.0f, 14.0f); }
        push_anim(a, A_PLAY, rng_range(&w->rng, 1.5f, 3.0f));
        push_anim(a, A_SNIFF, rng_range(&w->rng, 1.0f, 2.5f));
        if (rng_chance(&w->rng, 0.5f)) push_anim(a, A_LOOK, rng_range(&w->rng, 1.0f, 2.5f));
        break;
    }
    case IN_HUNT: {
        /* a bird of prey: eyes its prey, then glides over, stoops, strikes (see ST_HUNT) */
        int t = hunt_target(w, a);
        if (t < 0) { plan_intent(w, a, IN_WANDER); return; }
        actor_t *o = &w->act[t];
        a->target = t;
        world_log(w, "%s#%u eyes %s#%u", a->spr->name, a->id, o->spr->name, o->id);
        if (a->nav == NAV_PERCH) {
            s = plan_push(a, ST_FACE);
            if (s) s->x = o->x;
            push_anim(a, A_ALERT, rng_range(&w->rng, 0.8f, 1.6f));
        }
        s = plan_push(a, ST_HUNT);
        if (s) { s->place = t; s->anim = (int)o->id; s->z = rng_chance(&w->rng, 0.55f); }
        s = plan_push(a, ST_FLY);                       /* only after a miss: the catch leaves inside ST_HUNT */
        if (s) { s->x = screen_x(w, 10); s->y = air_y(w); s->z = cruise_z(w); }
        break;
    }
    case IN_WALLOW: {
        /* a wallow: to the puddle, into the mud on its side, rolling; then up and a good shake */
        int pi = find_puddle(w, a);
        if (pi < 0 || !ground) { plan_intent(w, a, IN_WANDER); return; }
        const object_t *o = &w->obj[pi];
        int z = clampi(w->ground_z + (int)lroundf((o->y - 1.0f - world_ground(w, o->x)) / 0.3f), w->ground_z, w->ground_z + 40);
        if (z <= o->z) z = o->z + 1;
        a->lane_z = z;
        plan_ground_move(w, a, o->x + rng_range(&w->rng, -3.0f, 3.0f), 0, z);
        push_anim(a, A_SNIFF, rng_range(&w->rng, 0.8f, 1.6f));
        push_anim(a, A_PLAY, rng_range(&w->rng, 5.0f, 10.0f));
        push_anim(a, A_GROOM, rng_range(&w->rng, 1.4f, 2.2f));
        world_log(w, "%s#%u heads for the mud", a->spr->name, a->id);
        break;
    }
    case IN_DRINK: {
        /* a drink: to the edge of the puddle on its own side, standing so that its mouth reaches over the water, then
         * sips (rings spread from its mouth) with a look round between them */
        int pi = find_puddle(w, a);
        if (pi < 0 || !ground) { plan_intent(w, a, IN_WANDER); return; }
        const object_t *o = &w->obj[pi];
        float md = a->prof.mouth_dx > 0 ? (float)a->prof.mouth_dx : 8.0f;
        int left = a->x < o->x;
        for (int k = 0; k < 2; k++) {
            float sx = left ? (float)o->bx0 + rng_range(&w->rng, 2.0f, 4.0f) - md : (float)o->bx1 - rng_range(&w->rng, 2.0f, 4.0f) + md;
            if (sx >= 10.0f && sx <= (float)w->w - 10.0f) break;
            left = !left;                                  /* no room on this side (the screen edge): the other one */
        }
        float nx = left ? (float)o->bx0 + 3.0f : (float)o->bx1 - 3.0f;
        float sx = nx + (left ? -md : md);
        /* the depth: its mouth (point mouth, in the drinking pose) at the middle of the water, so it stands a little
         * in front of the puddle with the head bent down into it */
        const frame_t *pf = &o->spr->frames[0];
        float mid = o->y - (float)(pf->h - 1) * 0.5f;
        float feet = mid - (float)(a->prof.mouth_dx > 0 ? a->prof.mouth_dy : -4);
        int z = clampi(w->ground_z + (int)lroundf((feet - world_ground(w, sx)) / 0.3f), w->ground_z, w->ground_z + 40);
        if (z <= o->z) z = o->z + 1;
        a->lane_z = z;
        plan_ground_move(w, a, clampf(sx, 10.0f, (float)w->w - 10.0f), 0, z);
        s = plan_push(a, ST_FACE);
        if (s) s->x = nx;
        int sips = rng_chance(&w->rng, 0.5f) ? 3 : 2;
        for (int k = 0; k < sips; k++) {
            if (k) push_anim(a, A_ALERT, rng_range(&w->rng, 0.8f, 1.8f));       /* head up between the sips (standing) */
            s = plan_push(a, ST_DRINK);
            if (s) { s->place = pi; s->dur = rng_range(&w->rng, 2.0f, 3.5f); s->y = 0.3f; }
        }
        push_anim(a, A_LOOK, rng_range(&w->rng, 1.0f, 2.0f));
        world_log(w, "%s#%u drinks at the puddle (x %d-%d)", a->spr->name, a->id, o->bx0, o->bx1);
        break;
    }
    case IN_SHELTER: {
        /* rain: to the nearest free spot under big leaves, lie down there until it stops, then shake off */
        int pi = find_shelter(w, a, 400.0f);
        if (pi < 0) { plan_intent(w, a, IN_WANDER); return; }
        place_t *p = &w->place[pi];
        p->occupant = actor_index(w, a);
        world_log(w, "%s#%u heads for shelter under %s", a->spr->name, a->id,
                  p->obj >= 0 ? w->obj[p->obj].spr->name : "leaves");
        plan_ground_move(w, a, p->x + rng_range(&w->rng, -2.0f, 2.0f), weather_at(w, WX_RAIN, a->x) > 0.45f, p->z);
        s = plan_push(a, ST_FACE);
        if (s) s->x = p->x + (rng_chance(&w->rng, 0.5f) ? -10.0f : 10.0f);
        s = plan_push(a, ST_SHELTER);
        if (s) s->place = pi;
        push_anim(a, A_GROOM, rng_range(&w->rng, 1.2f, 2.4f));        /* shakes the water off */
        push_anim(a, A_LOOK, rng_range(&w->rng, 1.0f, 2.5f));
        break;
    }
    case IN_FROLIC: {
        /* surrounded by animals: happy, runs into the middle of them, jumps around, sniffs everyone */
        float cx = a->x;
        if (!ground || crowd_around(w, a, 90, &cx) == 0) { plan_intent(w, a, IN_WANDER); return; }
        plan_ground_move(w, a, clampf(cx, 10, (float)w->w - 10), fabsf(cx - a->x) > 30, a->lane_z);
        for (int k = rng_between(&w->rng, 2, 4); k > 0; k--) {
            s = plan_push(a, ST_FACE);
            if (s) s->x = cx + rng_range(&w->rng, -30, 30);
            push_anim(a, A_PLAY, rng_range(&w->rng, 1.2f, 2.6f));
            push_anim(a, rng_chance(&w->rng, 0.7f) ? A_SNIFF : A_IDLE, rng_range(&w->rng, 0.8f, 2.0f));
            if (rng_chance(&w->rng, 0.4f)) plan_ground_move(w, a, clampf(cx + rng_range(&w->rng, -22, 22), 10, (float)w->w - 10), 0, a->lane_z);
        }
        break;
    }
    default:
        push_anim(a, A_IDLE, 1.0f);
        break;
    }
    (void)ground;
    world_log(w, "%s#%u → %s", a->spr->name, a->id, intent_name(a->intent));
}

static void choose_intent(world_t *w, actor_t *a)
{
    float score[IN_COUNT];
    memset(score, 0, sizeof score);
    const profile_t *p = &a->prof;

    if (a->hidden) {
        /* in a hideout: peek out, come out, stay, vanish */
        int is_eyes = (p->navmask & NAV_HIDDEN) && !(p->navmask & NAV_GROUND);
        if (is_eyes) {
            score[IN_WATCH] = (p->iw[IN_WATCH] + 0.1f) * (a->intent_age < 1 ? 2.0f : 1.0f);
            score[IN_VANISH] = (p->iw[IN_VANISH] + 0.5f) * (0.3f + a->boredom * 3.0f);
        } else {
            score[IN_PEEK] = (1.0f + p->curiosity * 3.0f) * (a->fear > 0.4f ? 0.3f : 1.0f);
            score[IN_EMERGE] = 2.5f * (1.0f - a->fear) * (a->fear > 0.35f ? 0.0f : 1.0f);
            score[IN_VANISH] = 0.4f + a->boredom * 2.5f;
            score[IN_REST] = 0.8f + a->fear * 3.0f;     /* stays hidden quietly */
            if (a->place >= 0 && w->place[a->place].type == PL_SETT) {
                score[IN_REST] += 1.0f + a->fatigue * 4.0f;
                score[IN_VANISH] *= 0.5f;               /* mostly it comes out again rather than staying down for good */
            }
        }
    } else {
        for (int i = 1; i < IN_COUNT; i++) score[i] = p->iw[i];
        int g = a->nav == NAV_GROUND;
        score[IN_FORAGE] *= g ? 0.5f + a->hunger : 0.0f;
        score[IN_REST] *= 0.3f + a->fatigue * 2.0f;
        score[IN_LEAVE] *= 0.3f + a->boredom * 2.5f;
        score[IN_HIDE] *= 0.4f + a->fear * 3.0f + a->boredom;
        if (!p->homes) score[IN_HIDE] = 0;
        score[IN_PEEK] = 0;
        score[IN_EMERGE] = 0;
        score[IN_WATCH] = 0;
        if (!p->burrow) score[IN_VANISH] = 0;
        else score[IN_VANISH] *= 0.3f + a->boredom * 3.0f + a->fear * 4.0f;
        if (!(p->navmask & NAV_CLIMB) || pick_ground_climb(w, a, 2000) < 0) score[IN_CLIMB] = 0;
        if (!(p->navmask & (NAV_PERCH | NAV_AIR)) || find_place(w, a, 1 << PL_PERCH, 1, 4000) < 0) score[IN_PERCH] = 0;
        if (!roost_available(w, a)) score[IN_ROOST] = 0;
        if (!p->hunts[0] || hunt_target(w, a) < 0) score[IN_HUNT] = 0;
        else score[IN_HUNT] *= 0.5f + a->hunger;
        /* rain: a creature that dislikes it wants to get under the leaves */
        float rain = weather_at(w, WX_RAIN, a->x);
        score[IN_SHELTER] = (p->shelter && g && rain > 0.2f && find_shelter(w, a, 400.0f) >= 0) ? 4.0f + rain * 8.0f : 0.0f;
        if (!g || find_puddle(w, a) < 0) score[IN_WALLOW] = 0;
        else score[IN_WALLOW] *= 1.0f + w->wx.wet * 2.0f;          /* fresh mud after the rain */
        /* a drink: more likely when it is tired (after running about) */
        if (!g || !has_anim(a, A_DRINK) || a->fear > 0.3f || find_puddle(w, a) < 0) score[IN_DRINK] = 0;
        else score[IN_DRINK] *= 0.6f + a->fatigue;
        /* badger: a new sett, bedding for one it has */
        if (!p->digs || !g || a->fear > 0.3f || rain > 0.3f || !sett_spot(w, a, NULL, NULL)) score[IN_DIG] = 0;
        if (!g || a->fear > 0.3f || rain > 0.3f || bedding_sett(w, a) < 0) score[IN_BEDDING] = 0;
        else score[IN_BEDDING] *= 0.5f + a->fatigue;          /* before a sleep */
        if (!g) { score[IN_GROOM] *= 0.2f; score[IN_SNIFF] = 0; }
        if (a->nav == NAV_AIR) score[IN_LOOK] *= 0.2f;
        if (a->nav == NAV_PERCH) { score[IN_LOOK] += 2.0f; score[IN_WANDER] *= 0.3f; }
        /* curiosity: running after small creatures (only when one is around and it is not tired) */
        if (!g || chase_target(w, a, (float)w->w) < 0) score[IN_CHASE] = 0;
        else score[IN_CHASE] *= (0.4f + p->curiosity) * (1.2f - a->fatigue);
        /* a pack animal notices it is far from the others and goes after them; alone it calls (whistles, with an
         * intent `call`; otherwise it only looks round), far from them now and then too */
        if (p->pack && g) {
            float d = pack_distance(w, a);
            if (d >= 1e8f) {
                if (p->iw[IN_CALL] > 0) score[IN_CALL] *= 2.5f;
                else score[IN_LOOK] += 1.0f;
            } else if (d > 70.0f) {
                score[IN_FOLLOW] += 2.0f + d / 40.0f;
                score[IN_CALL] *= d > 110.0f ? 1.0f + d / 150.0f : 0.0f;
            } else {
                score[IN_FOLLOW] *= 0.3f;
                score[IN_CALL] = 0;
            }
            /* sleep is catching: with one of them asleep nearby it wants to lie down by it too */
            if (heap_sleeper(w, a, 150.0f) >= 0) score[IN_REST] += 0.3f + a->fatigue * 2.0f;
        }
        /* (only out in the picture: one still coming in from beyond the edge would gather the others at the edge) */
        if (!p->pack || !g || a->fear > 0.3f || a->x < 20.0f || a->x > (float)w->w - 20.0f) score[IN_CALL] = 0;
        if (a->intent == IN_CALL) score[IN_CALL] = 0;           /* not straight again (it called twice already) */
        /* happy among other animals: the more of them around, the more it wants to play */
        if (score[IN_FROLIC] > 0) {
            int n = g ? crowd_around(w, a, 90, NULL) : 0;
            score[IN_FROLIC] *= n >= 2 ? 0.8f + (float)n * 0.3f : 0.0f;
        }
        /* variety: the same intent again is less likely */
        if (a->intent > 0 && a->intent < IN_COUNT && a->intent != IN_HIDE) score[a->intent] *= 0.45f;
    }
    /* weighted random choice (squared scores keep strong drives dominant) */
    int best = IN_WANDER;
    float total = 0;
    for (int i = 1; i < IN_COUNT; i++) if (score[i] > 0) total += score[i] * score[i];
    if (total > 0) {
        float u = rng_range(&w->rng, 0, total);
        for (int i = 1; i < IN_COUNT; i++) {
            if (score[i] <= 0) continue;
            u -= score[i] * score[i];
            if (u <= 0) { best = i; break; }
        }
    }
    if (a->hidden && best == IN_REST) {
        plan_clear(a);
        a->intent = IN_REST;
        int sett = a->place >= 0 && w->place[a->place].type == PL_SETT;
        push_anim(a, A_IDLE, sett ? rng_range(&w->rng, 8.0f, 25.0f) : rng_range(&w->rng, 2.0f, 6.0f));
        if (sett) a->fatigue = fmaxf(0, a->fatigue - 0.35f);
        return;
    }
    plan_intent(w, a, best);
}

/* ------------------------------------------------------------------ */
/* perception                                                          */
/* ------------------------------------------------------------------ */

static void perceive(world_t *w, actor_t *a, float dt)
{
    int me = actor_index(w, a);
    char key[NF_NAME + 2];
    snprintf(key, sizeof key, " %s ", a->spr->name);
    float danger = 0, dread = 0;
    float dx_danger = 0, dx_dread = 0;
    for (int i = 0; i < w->nstim; i++) {
        stim_t *s = &w->stim[i];
        if (s->src == me) continue;
        float d = fabsf(s->x - a->x) + fabsf(s->y - a->y) * 0.6f;
        if (d > s->r) continue;
        if (s->kind == ST_DANGER && s->src == SRC_UNSEEN) {
            /* something nobody can see: sensed, not seen (the fog does not hide it); the timid feel it from afar,
             * the bold only close by, the fearless not at all */
            float k = s->strength * (1.0f - d / s->r) * (0.35f + 1.3f * a->prof.fear);
            if (a->prof.fear > 0 && k > dread) { dread = k; dx_dread = s->x - a->x; }
            continue;
        }
        if (s->kind == ST_DANGER && d > s->r * sight_at(w, a->x)) continue;   /* fog: it sees the predator later */
        if (s->kind == ST_DANGER && s->src >= 0 &&
            (strstr(w->act[s->src].prof.scares, key) || strstr(w->act[s->src].prof.hunts, key))) {
            float k = s->strength * (1.0f - d / s->r);
            if (k > danger) { danger = k; dx_danger = s->x - a->x; }
        } else if (s->kind == ST_NOISE && !a->hidden && a->intent != IN_FLEE && a->intent != IN_HIDE) {
            /* curious creatures turn towards a sound */
            if (a->nav == NAV_GROUND && rng_float(&w->rng) < a->prof.curiosity * dt * 2.0f &&
                a->step < a->nplan && a->plan[a->step].kind != ST_ANIM) {
                step_t st[2];
                memset(st, 0, sizeof st);
                st[0].kind = ST_FACE; st[0].x = s->x; st[0].place = -1;
                st[1].kind = ST_ANIM; st[1].anim = A_ALERT; st[1].dur = rng_range(&w->rng, 0.8f, 1.8f); st[1].place = -1;
                plan_interrupt(a, st, 2);
            }
        }
    }
    danger *= 0.5f + a->prof.fear;
    if (dread > danger) { danger = dread; dx_danger = dx_dread; }
    if (danger > 0) a->fear = fmaxf(a->fear, danger);
    else a->fear = fmaxf(0, a->fear - dt * 0.06f);

    /* fear -> freeze and run to a hideout */
    if (a->fear > 0.55f && a->prof.burrow && a->intent != IN_VANISH) {
        plan_intent(w, a, IN_VANISH);
        return;
    }
    /* just unrolled: it has seen that nothing happens to it and walks on, wary */
    if (a->roll_cool > 0) {
        if (!(a->intent == IN_HIDE && a->anim == A_FREEZE)) {
            a->roll_cool -= dt;
            a->fear = fminf(a->fear, 0.5f);
        }
    }
    /* (a burrower only digs in, above: it must not flip between digging in and running every tick) */
    if (a->fear > 0.55f && !a->prof.burrow && !a->hidden && a->intent != IN_HIDE && a->intent != IN_FLEE && a->nav == NAV_GROUND) {
        plan_clear(a);
        a->intent = IN_HIDE;
        if (rolls_up(a)) {
            /* a hedgehog does not run: it rolls up where it stands and waits (the clip's `_out` unrolls it) */
            push_anim(a, A_FREEZE, rng_range(&w->rng, 4.0f, 8.0f));
            a->roll_cool = rng_range(&w->rng, 25.0f, 45.0f);
            push_anim(a, A_LOOK, rng_range(&w->rng, 1.5f, 3.0f));
            world_log(w, "%s#%u rolls up", a->spr->name, a->id);
            return;
        }
        if (a->prof.anim[A_FREEZE] != a->prof.anim[A_IDLE] && rng_chance(&w->rng, 0.7f)) {
            step_t *s = plan_push(a, ST_FACE);
            if (s) s->x = a->x + dx_danger;
            push_anim(a, A_FREEZE, rng_range(&w->rng, 0.6f, 1.8f));
        }
        plan_hide(w, a, 1);
        world_log(w, "%s#%u: danger! → %s", a->spr->name, a->id, intent_name(a->intent));
    }
}

/* ------------------------------------------------------------------ */
/* step execution                                                      */
/* ------------------------------------------------------------------ */

static float approach(float v, float target, float maxstep)
{
    float d = target - v;
    if (fabsf(d) <= maxstep) return target;
    return v + sgnf(d) * maxstep;
}

static float clip_speed(const actor_t *a, int anim, float fallback)
{
    const clip_t *c = &a->spr->clips[a->prof.anim[anim]];
    return c->speed > 0 ? c->speed : fallback;
}

/* A fresh molehill where a mole surfaces (not on top of another one, at most a dozen in a scene). */
static void add_molehill(world_t *w, actor_t *a)
{
    int n = 0;
    for (int i = 0; i < w->nobj; i++) {
        if (strcmp(w->obj[i].spr->name, "molehill") != 0) continue;
        if (fabsf(w->obj[i].x - a->x) < 8.0f) return;
        n++;
    }
    if (n >= 12) return;
    world_add_object(w, "molehill", a->x, world_ground_at(w, a->x, a->zf) + 1.0f, (int)a->zf + 2,
                     rng_chance(&w->rng, 0.5f), rng_next(&w->rng) | 1);
}

/* Turned earth where the boar's snout is: a new patch, or (once there are enough) the oldest one moves here. */
#define MAX_ROOTED 24
static void add_rooted(world_t *w, actor_t *a)
{
    float hx = a->x + (float)a->facing * (float)a->prof.head_dx;
    if (hx < -4.0f || hx > (float)w->w + 4.0f) return;
    float y = world_ground_at(w, hx, a->zf) + 1.0f;
    int z = (int)a->zf + 1;
    int list[MAX_ROOTED], n = 0;
    for (int i = 0; i < w->nobj && n < MAX_ROOTED; i++) {
        if (strcmp(w->obj[i].spr->name, "rooted") != 0) continue;
        if (fabsf(w->obj[i].x - hx) < 4.0f && fabsf(w->obj[i].y - y) < 2.0f) return;   /* already turned here */
        list[n++] = i;
    }
    if (n >= MAX_ROOTED) {
        world_move_object(w, list[w->rooted_ring++ % n], hx, y, z);
        return;
    }
    world_add_object(w, "rooted", hx, y, z, rng_chance(&w->rng, 0.5f), rng_next(&w->rng) | 1);
}

/* A puddle on the screen to wallow in (nearest), or -1. */
static int find_puddle(const world_t *w, const actor_t *a)
{
    int best = -1;
    float bd = 1e9f;
    for (int i = 0; i < w->nobj; i++) {
        const object_t *o = &w->obj[i];
        if (strcmp(o->spr->name, "puddle") != 0 || o->x < 20.0f || o->x > (float)w->w - 20.0f) continue;
        float d = fabsf(o->x - a->x);
        if (d < bd) { bd = d; best = i; }
    }
    return best;
}

/* ------------------------------------------------------------------ */
/* meat                                                                */
/* ------------------------------------------------------------------ */

int meat_add(world_t *w, float x, float y, int z, int bites)
{
    for (int m = 0; m < MAX_MEAT; m++) {
        if (w->meat[m].used) continue;
        int oi = world_add_object(w, "meat", x, y, z, rng_chance(&w->rng, 0.5f), rng_next(&w->rng) | 1);
        if (oi < 0) return -1;
        w->meat[m].used = 1;
        w->meat[m].obj = oi;
        w->meat[m].left = w->meat[m].total = (float)bites;
        w->meat[m].carrier = 0;
        return m;
    }
    return -1;
}

void actor_take_meat(world_t *w, actor_t *a, int m)
{
    if (m < 0 || m >= MAX_MEAT || !w->meat[m].used) return;
    w->meat[m].carrier = actor_index(w, a) + 1;
    a->meat = m + 1;
}

/* Where carried meat hangs: from the mouth of the pose it shows (standing holding it, or walking). */
static void meat_follow(world_t *w, actor_t *a)
{
    meat_t *m = &w->meat[a->meat - 1];
    int hold = a->anim == A_CARRY && a->prof.hold_dx;
    float dx = (float)(hold ? a->prof.hold_dx : a->prof.carry_dx), dy = (float)(hold ? a->prof.hold_dy : a->prof.carry_dy);
    object_t *o = &w->obj[m->obj];
    o->flip = a->facing < 0;
    world_move_object(w, m->obj, a->x + (float)a->facing * (dx + 1.0f), a->y + dy + 3.0f, (int)a->zf + 2);
}

/* It lets go of its meat: it falls to the ground in front of it. */
static void meat_drop(world_t *w, actor_t *a)
{
    if (!a->meat) return;
    meat_t *m = &w->meat[a->meat - 1];
    a->meat = 0;
    m->carrier = 0;
    float x = a->x + (float)a->facing * (float)(a->prof.carry_dx + 1);
    if (x < 2.0f || x > (float)w->w - 2.0f) {       /* carried off the screen: gone with it */
        world_set_object_base(w, m->obj, "gone");
        m->used = 0;
        return;
    }
    world_move_object(w, m->obj, x, world_ground_at(w, x, a->zf) + 1.0f, (int)a->zf + 1);
}

/* One bite: the meat gets smaller (four sizes), eaten up it is gone. Returns 1 when nothing is left. */
static int meat_bite(world_t *w, int mi)
{
    meat_t *m = &w->meat[mi];
    if (!m->used) return 1;
    m->left -= 1.0f;
    if (m->left <= 0.0f) {
        world_set_object_base(w, m->obj, "gone");
        m->used = 0;
        return 1;
    }
    float f = m->left / m->total;
    world_set_object_base(w, m->obj, f > 0.75f ? "idle" : f > 0.5f ? "bite1" : f > 0.25f ? "bite2" : "bite3");
    return 0;
}

/* Takes the creature out of the scene (it left, or it was caught). */
static void remove_actor(world_t *w, actor_t *a)
{
    meat_drop(w, a);
    if (a->place >= 0) w->place[a->place].occupant = -1;
    for (int i = 0; i < w->nplace; i++)
        if (w->place[i].occupant == actor_index(w, a)) w->place[i].occupant = -1;
    a->alive = 0;
    w->population--;
}

/* Climbing in or out of a hollow the body lies over the lower lip: from this far below the opening's middle (in
 * its half height) it is no longer cut by the opening (cut down to the very bottom, a gap showed at the lip). */
#define HOLLOW_LIP 0.4f

/* ST_HUNT: where the owl's talons have to be so that they close around prey standing at (px, py). */
#define HUNT_TALON_DX 7.0f
#define HUNT_TALON_DY 8.0f

/* Returns 1 if the step is finished. */
static int exec_step(world_t *w, actor_t *a, step_t *s, float dt)
{
    int first = !a->step_init;
    a->step_init = 1;
    switch (s->kind) {
    case ST_MOVE:
    case ST_RUNTO: {
        int run = s->kind == ST_RUNTO;
        set_anim(a, run ? A_RUN : A_MOVE);
        if (in_transition(a)) return 0;
        float spd = clip_speed(a, run ? A_RUN : A_MOVE, run ? a->prof.run : a->prof.walk) * a->speed_mul;
        float dx = s->x - a->x;
        if (fabsf(dx) < 0.6f) return 1;
        a->facing = dx < 0 ? -1 : 1;
        float st = sgnf(dx) * spd * dt;
        if (fabsf(st) > fabsf(dx)) st = dx;
        a->x += st;
        a->moved = st;
        a->nav = NAV_GROUND;
        a->path = -1;
        a->zf = approach(a->zf, (float)s->z, dt * 12.0f);
        a->y = world_ground_at(w, a->x, a->zf);
        return 0;
    }
    case ST_CLIMB: {
        float dy = s->y - a->y;
        set_anim(a, dy < 0 ? A_CLIMB : A_CLIMB_DOWN);
        a->nav = NAV_CLIMB;
        a->x = approach(a->x, s->x, dt * 20.0f);
        a->zf = approach(a->zf, (float)s->z, dt * 12.0f);
        if (fabsf(dy) < 0.6f) {
            if (fabsf(s->y - world_ground(w, a->x)) < 1.0f) a->nav = NAV_GROUND;
            return 1;
        }
        /* down to the ground: stop when the head touches it (not with the anchor, the head would sink into the ground) */
        float gl = world_ground(w, a->x) - climb_depth(a);
        if (s->y > gl && s->y >= world_ground(w, a->x) - 1.0f && a->y >= gl - 0.6f) {
            a->y = gl;
            a->nav = NAV_GROUND;
            return 1;
        }
        float spd = clip_speed(a, dy < 0 ? A_CLIMB : A_CLIMB_DOWN, a->prof.climb) * a->speed_mul;
        /* short stops while climbing */
        if (fmodf(a->step_t, 2.6f) > 2.2f) { set_anim(a, A_CLING); return 0; }
        a->y = approach(a->y, s->y, spd * dt);
        return 0;
    }
    case ST_PATH: {
        navpath_t *p = &w->path[s->place];
        if (first || a->path != s->place) {
            a->path = s->place;
            a->path_t = path_nearest(p, a->x, a->y, NULL);
        }
        int climb = p->kind == PATH_CLIMB;
        float target = clampf(s->x, 0, p->len);
        float d = target - a->path_t;
        if (fabsf(d) < 0.4f) {
            a->path_t = target;
            if (fabsf(a->y - world_ground(w, a->x)) < 2.0f + (climb ? climb_depth(a) : 0.0f)) {
                /* off the path at the foot of the trunk: it settles onto the ground (that only happens off a path;
                 * a creature left "on" the path stayed hanging in the air at the foot of the trunk) */
                a->nav = NAV_GROUND;
                a->path = -1;
            }
            return 1;
        }
        /* movement direction from the path geometry -> animation */
        float nx, ny;
        path_point(p, a->path_t + (d > 0 ? 1.0f : -1.0f), &nx, &ny);
        int up = ny < a->y - 0.05f;
        int anim = climb ? (up ? A_CLIMB : A_CLIMB_DOWN) : A_MOVE;
        set_anim(a, anim);
        if (!climb && fabsf(nx - a->x) > 0.05f) a->facing = nx < a->x ? -1 : 1;
        float spd = clip_speed(a, anim, climb ? a->prof.climb : a->prof.walk) * a->speed_mul;
        if (climb && fmodf(a->step_t, 2.6f) > 2.2f) { set_anim(a, A_CLING); return 0; }
        a->path_t = approach(a->path_t, target, spd * dt);
        path_point(p, a->path_t, &a->x, &a->y);
        if (climb) {
            /* the climbing pose reaches below the anchor: at the foot of the trunk it stays this far above the ground */
            float gl = world_ground(w, a->x) - climb_depth(a);
            if (a->y > gl) a->y = gl;
        }
        a->nav = climb ? NAV_CLIMB : NAV_PERCH;
        a->zf = approach(a->zf, (float)s->z, dt * 12.0f);
        return 0;
    }
    case ST_HANG: {
        navpath_t *p = &w->path[s->place];
        if (first) {
            path_point(p, s->x, &a->x, &a->y);
            a->zf = (float)p->z;
            a->nav = NAV_PERCH;
            a->facing = rng_chance(&w->rng, 0.5f) ? 1 : -1;
            a->anim = -1;
            set_anim(a, A_LAND);
            world_log(w, "%s#%u hangs under a branch", a->spr->name, a->id);
        }
        const clip_t *c = &a->spr->clips[a->clip];
        if (a->anim == A_LAND && a->ct >= clip_duration(c)) set_anim(a, A_HANG);
        if (a->step_t >= s->dur && a->anim != A_TAKEOFF) set_anim(a, A_TAKEOFF);
        if (a->anim == A_TAKEOFF && a->ct >= clip_duration(&a->spr->clips[a->clip])) {
            a->nav = NAV_AIR;
            a->y += 4.0f;
            a->path = -1;
            return 1;
        }
        return 0;
    }
    case ST_HOLLOW: {
        place_t *p = &w->place[s->place];
        int objz = p->obj >= 0 ? w->obj[p->obj].z : p->z + 4;
        if (first) {
            a->x = p->ex;
            a->y = p->ey;
            a->zf = (float)p->z;
            a->nav = NAV_PERCH;
            a->place = s->place;
            p->occupant = actor_index(w, a);
            set_anim(a, A_HOLLOW);
            a->mask_place = s->place + 1;
            a->mask_floor = 32767;
            a->bob = rng_range(&w->rng, 4.0f, 10.0f);     /* countdown until the head pokes out */
            world_log(w, "%s#%u in a hollow", a->spr->name, a->id);
        }
        a->bob -= dt;
        if (a->anim == A_HOLLOW && a->bob <= 0 && a->step_t < s->dur - 4.0f) {
            set_anim(a, A_HOLLOW_PEEK);
            a->zf = (float)(objz + 2);                  /* head in front of the interior edge, behind the rim */
            a->bob = rng_range(&w->rng, 2.5f, 5.0f);
        } else if (a->anim == A_HOLLOW_PEEK && a->bob <= 0) {
            set_anim(a, A_HOLLOW);
            a->zf = (float)p->z;
            a->bob = rng_range(&w->rng, 6.0f, 14.0f);
        }
        if (a->step_t >= s->dur) {
            p->occupant = -1;
            a->place = -1;
            a->mask_place = 0;
            a->nav = NAV_AIR;
            a->zf = (float)cruise_z(w);
            return 1;
        }
        return 0;
    }
    case ST_FLY: {
        set_anim(a, A_MOVE);
        a->nav = NAV_AIR;
        float dx = s->x - a->x, dy = s->y - a->y;
        float d = sqrtf(dx * dx + dy * dy);
        if (d < 1.0f) {
            if (s->place >= 0 && w->place[s->place].type == PL_PERCH) a->nav = NAV_PERCH;
            return 1;
        }
        if (a->step_t > 25.0f) {
            /* it never got there: not perched (that sat it on the air) - the plan ends, it chooses again in flight */
            a->step = a->nplan - 1;
            return 1;
        }
        float spd = (a->intent == IN_FLEE ? a->prof.run : a->prof.walk) * a->speed_mul;
        float st = fminf(d, spd * dt);
        a->bob += dt * 3.0f;
        a->x += dx / d * st;
        a->y += dy / d * st + sinf(a->bob) * 0.08f * spd * dt;
        if (fabsf(dx) > 0.5f) a->facing = dx < 0 ? -1 : 1;
        /* while flying keep a safe depth in front of trunks; drop to the target depth only close to the target */
        float cz = fmaxf((float)s->z, (float)cruise_z(w));
        a->zf = approach(a->zf, d < 14.0f ? (float)s->z : cz, dt * 14.0f);
        return 0;
    }
    case ST_CALL:
        set_anim(a, A_CALL);
        /* once per call (`place` marks it done: an interruption, e.g. turning to a sound, restarts the step) */
        if (first && s->place < 0) { pack_answer(w, a); s->place = 1; }
        return a->step_t >= s->dur;
    case ST_DRINK:
        set_anim(a, A_DRINK);
        if (s->place >= 0 && s->place < w->nobj && !in_transition(a)) {
            /* each sip: a ring spreading on the water from its mouth */
            const object_t *o = &w->obj[s->place];
            s->y -= dt;
            if (s->y <= 0) {
                s->y = rng_range(&w->rng, 0.5f, 1.1f);
                float mx = a->x + (float)(a->facing * (a->prof.mouth_dx > 0 ? a->prof.mouth_dx : 8));
                float top = o->y - (float)o->spr->frames[0].h + 2.0f;
                float my = clampf(a->y + (float)(a->prof.mouth_dx > 0 ? a->prof.mouth_dy : -4) + 1.0f, top, o->y - 1.0f);
                if (mx >= (float)o->bx0 + 1.0f && mx <= (float)o->bx1 - 1.0f) weather_ring(w, mx, my, o->z + 1);
            }
        }
        return a->step_t >= s->dur;
    case ST_DROP:
        meat_drop(w, a);
        return 1;
    case ST_FEED: {
        /* eating from the meat: head down at it, a bite every second or so */
        if (s->place < 0 || s->place >= MAX_MEAT || !w->meat[s->place].used) return 1;
        set_anim(a, A_EAT);
        if (in_transition(a)) return 0;
        if (first) s->y = rng_range(&w->rng, 0.6f, 1.2f);
        s->y -= dt;
        if (s->y <= 0) {
            s->y = rng_range(&w->rng, 0.9f, 1.6f);
            if (meat_bite(w, s->place)) {
                world_log(w, "%s#%u eats the last of the meat", a->spr->name, a->id);
                return 1;
            }
        }
        return a->step_t >= s->dur;
    }
    case ST_ANIM:
        set_anim(a, s->anim);
        /* rolled up into a ball it stays so until it has calmed down (at most half a minute) */
        if (s->anim == A_FREEZE && rolls_up(a) && a->fear > 0.3f && a->step_t < 30.0f) return 0;
        if (s->dur > 0) return a->step_t >= s->dur;
        return a->step_t >= clip_duration(&a->spr->clips[a->clip]);
    case ST_FACE:
        if (fabsf(s->x - a->x) > 0.5f) a->facing = s->x < a->x ? -1 : 1;
        return 1;
    case ST_DEPTH:
        a->zf = approach(a->zf, (float)s->z, dt * 30.0f / fmaxf(s->dur, 0.05f) * 0.2f + dt * 8.0f);
        return a->step_t >= s->dur && fabsf(a->zf - (float)s->z) < 0.5f;
    case ST_ENTER: {
        if (s->place < 0 || s->place >= w->nplace) return 1;
        place_t *p = &w->place[s->place];
        if (first) {
            if (p->obj >= 0 && p->type == PL_ENTRY) {
                char clip[16];
                snprintf(clip, sizeof clip, "rustle%d", p->sub);
                world_play_object_clip(w, p->obj, clip);
            }
            world_stimulus(w, p->x, p->y, 60, ST_NOISE, 0.4f, 0.8f, actor_index(w, a));
        }
        if (p->type == PL_HOLLOW && a->nav == NAV_CLIMB) {
            /* climbing into a hollow: it slides up into the opening, only what is inside the
             * opening (or still below it on the bark) is visible */
            float cx, cy, rx, ry;
            world_hollow_opening(w, s->place, &cx, &cy, &rx, &ry);
            if (first) { a->mask_place = s->place + 1; a->mask_floor = (int)ceilf(cy + ry * HOLLOW_LIP); a->path = -1; }
            set_anim(a, A_CLIMB);
            a->x = approach(a->x, cx, dt * 12.0f);
            float ty = cy - 18.0f;
            a->y = approach(a->y, ty, dt * fmaxf(8.0f, a->prof.climb * 0.6f));
            if (fabsf(a->y - ty) < 0.5f) {
                a->hidden = 1;
                a->nav = NAV_HIDDEN;
                a->place = s->place;
                a->mask_place = 0;
                p->occupant = actor_index(w, a);
                world_log(w, "%s#%u hid", a->spr->name, a->id);
                return 1;
            }
            return 0;
        }
        if (p->type == PL_SETT) {
            /* nose first down the tunnel: it walks to the spot in front of the mouth first (it may have finished
             * digging, or come, from the other side), turns down the tunnel, tips forward and the ground swallows it */
            if (first) { a->nav = NAV_GROUND; a->zf = (float)p->z; }
            float tx = p->x - (float)p->sub * SETT_DIVE_DX;
            if (!clip_is(a, sprite_clip_index(a->spr, "dive")) && fabsf(tx - a->x) > 1.0f) {
                set_anim(a, A_MOVE);
                if (in_transition(a)) return 0;
                float ox = a->x;
                a->facing = tx < a->x ? -1 : 1;
                a->x = approach(a->x, tx, dt * fmaxf(4.0f, a->prof.walk * a->speed_mul));
                a->moved = a->x - ox;
                a->y = world_ground_at(w, a->x, a->zf);
                return 0;
            }
            a->facing = p->sub;
            a->sett_floor = s->place + 1;
            a->x = approach(a->x, tx, dt * 8.0f);
            a->y = world_ground_at(w, a->x, a->zf);
            play_clip(a, "dive");
            if (!clip_done(a)) return 0;
            a->hidden = 1;
            a->nav = NAV_HIDDEN;
            a->place = s->place;
            p->occupant = actor_index(w, a);
            a->fatigue = fmaxf(a->fatigue, 0.7f);           /* down there it sleeps for a while */
            world_log(w, "%s#%u went down its sett", a->spr->name, a->id);
            return 1;
        }
        /* going inside: the depth drops behind the leaves */
        set_anim(a, a->nav == NAV_CLIMB ? A_CLIMB : A_MOVE);
        a->zf = approach(a->zf, (float)p->z, dt * 14.0f);
        if (a->nav == NAV_GROUND) {
            a->x = approach(a->x, p->x + (float)a->facing * 3.0f, dt * a->prof.walk);
            a->y = world_ground_at(w, a->x, a->zf);
        }
        if (a->step_t > 0.7f && fabsf(a->zf - (float)p->z) < 0.5f) {
            a->hidden = 1;
            a->nav = NAV_HIDDEN;
            a->place = s->place;
            p->occupant = actor_index(w, a);
            world_log(w, "%s#%u hid", a->spr->name, a->id);
            return 1;
        }
        return 0;
    }
    case ST_EXIT: {
        place_t *p = &w->place[s->place];
        if (p->type == PL_HOLLOW && (a->prof.navmask & NAV_CLIMB)) {
            /* head first out of the opening and down the bark, masked by the opening */
            float cx, cy, rx, ry;
            world_hollow_opening(w, s->place, &cx, &cy, &rx, &ry);
            float floor_y = cy + ry;
            if (first) {
                a->hidden = 0;
                a->nav = NAV_CLIMB;
                a->x = cx;
                a->y = cy - 18.0f;
                a->zf = (float)(p->path >= 0 ? w->path[p->path].z : p->z + 5);
                a->mask_place = s->place + 1;
                a->mask_floor = (int)ceilf(cy + ry * HOLLOW_LIP);
                p->occupant = -1;
                a->place = -1;
                world_stimulus(w, p->x, p->y, 60, ST_NOISE, 0.4f, 0.8f, actor_index(w, a));
            }
            set_anim(a, A_CLIMB_DOWN);
            float ty = floor_y + 12.0f;
            a->x = approach(a->x, p->climb_x, dt * 6.0f);
            a->y = approach(a->y, ty, dt * fmaxf(8.0f, a->prof.climb * 0.5f));
            if (fabsf(a->y - ty) < 0.5f) { a->mask_place = 0; return 1; }
            return 0;
        }
        if (p->type == PL_SETT) {
            /* head first out of the tunnel, a look round, then the body follows */
            if (first) {
                a->sett_floor = s->place + 1;
                a->hidden = 0;
                a->nav = NAV_GROUND;
                a->facing = -p->sub;
                a->zf = (float)p->z;
                a->x = p->x - (float)p->sub * SETT_RISE_DX;
                a->y = world_ground_at(w, a->x, a->zf);
                p->occupant = -1;
                a->place = -1;
                world_stimulus(w, p->x, p->y, 40, ST_NOISE, 0.3f, 0.6f, actor_index(w, a));
                world_log(w, "%s#%u comes out of its sett", a->spr->name, a->id);
            }
            play_clip(a, "rise");
            return clip_done(a);
        }
        if (first) {
            a->hidden = 0;
            a->x = p->type == PL_HOLLOW ? p->climb_x : p->x;
            a->y = p->type == PL_HOLLOW ? p->y : world_ground_at(w, p->x, (float)p->z);
            a->zf = (float)p->z;
            a->nav = p->type == PL_HOLLOW ? NAV_CLIMB : NAV_GROUND;
            p->occupant = -1;
            a->place = -1;
            if (p->obj >= 0 && p->type == PL_ENTRY) {
                char clip[16];
                snprintf(clip, sizeof clip, "rustle%d", p->sub);
                world_play_object_clip(w, p->obj, clip);
            }
            world_stimulus(w, p->x, p->y, 60, ST_NOISE, 0.4f, 0.8f, actor_index(w, a));
        }
        set_anim(a, A_IDLE);
        return a->step_t > 0.4f;
    }
    case ST_PEEK: {
        place_t *p = &w->place[s->place];
        if (p->type == PL_SETT) {
            /* only the head and shoulders out of the mouth, looking round; then back down */
            if (first) {
                a->sett_floor = s->place + 1;
                a->hidden = 0;
                a->facing = -p->sub;
                a->zf = (float)p->z;
                a->x = p->x - (float)p->sub * SETT_RISE_DX;
                a->y = world_ground_at(w, a->x, a->zf);
                play_clip(a, "peek_up");
                world_log(w, "%s#%u peeks out of its sett", a->spr->name, a->id);
            }
            float sink = clip_duration(&a->spr->clips[sprite_clip_index(a->spr, "sink") >= 0 ?
                                                      sprite_clip_index(a->spr, "sink") : a->clip]);
            if (a->step_t >= s->dur) { a->hidden = 1; return 1; }
            if (a->step_t >= s->dur - sink) play_clip(a, "sink");
            else if (a->clip == sprite_clip_index(a->spr, "peek_up") && clip_done(a)) play_clip(a, "peek");
            return 0;
        }
        place_t *home = a->place >= 0 ? &w->place[a->place] : p;
        int in_hollow = p->type == PL_HOLLOW;
        if (first) {
            a->hidden = 0;
            a->facing = rng_chance(&w->rng, 0.5f) ? 1 : -1;
            a->x = p->x - (float)(a->prof.head_dx * a->facing);
            a->y = p->y - 1.0f - (float)a->prof.head_dy;
            a->zf = (float)p->z;
            if (in_hollow) {
                /* only the head in the opening: in front of the dark inside, behind the rim */
                a->mask_place = s->place + 1;
                a->mask_floor = 32767;
                a->zf = (float)((p->obj >= 0 ? w->obj[p->obj].z : p->z) + 2);
            }
            if (p->obj >= 0 && p->type == PL_PEEK) {
                char clip[16];
                snprintf(clip, sizeof clip, "open%d", p->sub);
                world_play_object_clip(w, p->obj, clip);
            }
            if (a->spr->nclips && sprite_clip_index(a->spr, "appear") >= 0) set_anim(a, A_APPEAR);
            world_log(w, "%s#%u peeks out", a->spr->name, a->id);
        }
        (void)home;
        float t = a->step_t;
        if (t < 0.6f) {
            if (a->anim != A_APPEAR) set_anim(a, A_IDLE);
        } else if (t < s->dur - 0.7f) {
            /* follows the nearest movement (a firefly, another creature) */
            int tg = nearest_mover(w, a, 160);
            if (tg >= 0 && (int)(t * 2.0f) % 3 == 0) a->facing = w->act[tg].x < a->x ? -1 : 1;
            set_anim(a, s->anim ? s->anim : ((int)(t / 2.5f) % 2 ? A_LOOK : A_IDLE));
        } else if (t < s->dur) {
            if (a->anim != A_VANISH) {
                if (sprite_clip_index(a->spr, "vanish") >= 0) set_anim(a, A_VANISH);
                if (p->obj >= 0 && p->type == PL_PEEK) {
                    char clip[16];
                    snprintf(clip, sizeof clip, "close%d", p->sub);
                    world_play_object_clip(w, p->obj, clip);
                }
            }
        } else {
            a->hidden = 1;
            a->mask_place = 0;
            return 1;
        }
        if (in_hollow) {
            /* keep the head in the opening when it turns (after the turn above: before it, the tail
             * showed there for a moment) */
            float cx, cy, rx, ry;
            world_hollow_opening(w, s->place, &cx, &cy, &rx, &ry);
            a->x = cx - (float)(a->prof.head_dx * a->facing);
            a->y = cy + 1.0f - (float)a->prof.head_dy;
        }
        return 0;
    }
    case ST_DIG: {
        /* digging a sett: bouts of scraping with the forepaws (soil flying back under the belly), kicking the loose
         * soil out with the hind legs, a look round; the hole and the spoil heap grow stage by stage, the badger
         * works its way a little into the hole. s->place = the sett object, s->y = progress it started from. */
        int dir = s->z >= 0 ? 1 : -1;
        if (first) {
            int oi = -1;
            for (int i = 0; i < w->nobj; i++)
                if (is_sett(w, i) && fabsf(w->obj[i].x - s->x) < 2.0f) { oi = i; break; }
            s->y = 0;
            if (oi < 0) {
                oi = world_add_object(w, "sett", s->x, world_ground_at(w, s->x, a->zf), (int)a->zf, dir < 0,
                                      rng_next(&w->rng) | 1);
                if (oi >= 0) world_set_object_base(w, oi, "stage0");
                world_log(w, "%s#%u starts digging a sett", a->spr->name, a->id);
            } else {
                const char *cn = w->obj[oi].spr->clips[w->obj[oi].base_clip].name;
                if (strncmp(cn, "stage", 5) == 0) s->y = (float)atoi(cn + 5) / 4.0f;
                /* the tunnel goes the way the sett was started, whoever planned what (two badgers may have
                 * picked the same spot from opposite sides) */
                dir = w->obj[oi].flip ? -1 : 1;
                s->z = dir;
                world_log(w, "%s#%u digs on at its sett", a->spr->name, a->id);
            }
            s->place = oi;
            s->anim = (int)(s->y * 4.0f);
            a->facing = dir;
        }
        if (!is_sett(w, s->place)) return 1;
        {
            /* not at the face of the hole (it came from the other side): before it starts it walks round; the
             * walk does not count as digging */
            float fx = s->x - (float)dir * SETT_DIG_DX;
            if (a->step_t <= dt * 1.01f && fabsf(fx - a->x) > 3.0f) {
                set_anim(a, A_MOVE);
                if (!in_transition(a)) {
                    float ox = a->x;
                    a->facing = fx < a->x ? -1 : 1;
                    a->x = approach(a->x, fx, dt * fmaxf(4.0f, a->prof.walk * a->speed_mul));
                    a->moved = a->x - ox;
                }
                a->y = world_ground_at(w, a->x, a->zf);
                a->step_t = 0.0f;
                return 0;
            }
            a->facing = dir;
        }
        float prog = s->y + a->step_t / s->dur;
        int stage = prog >= 1.0f ? 3 : (int)(prog * 4.0f);
        if (stage > 3) stage = 3;
        if (stage != s->anim) {
            char cn[24];
            snprintf(cn, sizeof cn, "stage%d", stage);
            world_set_object_base(w, s->place, cn);
            s->anim = stage;
        }
        float c = fmodf(a->step_t, 5.6f);
        if (c < 3.6f) play_clip(a, "burrow");
        else if (c < 5.0f) play_clip(a, "kick");
        else set_anim(a, A_LOOK);
        if (c < 5.0f && rng_float(&w->rng) < dt * 0.4f)
            world_stimulus(w, a->x, a->y, 45, ST_NOISE, 0.3f, 0.6f, actor_index(w, a));
        a->x = approach(a->x, s->x - (float)dir * (SETT_DIG_DX - 4.0f * fminf(prog, 1.0f)), dt * 1.5f);
        a->y = world_ground_at(w, a->x, a->zf);
        if (prog < 1.0f) return 0;
        int np = w->nplace;
        world_places_from_object(w, s->place);
        world_log(w, "%s#%u has dug a sett", a->spr->name, a->id);
        if (w->nplace > np && a->step + 1 < a->nplan && a->plan[a->step + 1].kind == ST_ENTER) {
            a->plan[a->step + 1].place = np;
            w->place[np].occupant = actor_index(w, a);
        }
        return 1;
    }
    case ST_BEDDING: {
        if (s->place < 0 || s->place >= w->nplace) return 1;
        place_t *p = &w->place[s->place];
        int me = actor_index(w, a);
        if (p->type != PL_SETT || (p->occupant >= 0 && p->occupant != me)) return 1;
        int dir = p->sub;
        float tx = p->x - (float)dir * SETT_RISE_DX;              /* where it stands when it comes out = where it backs in */
        if (first) {
            s->anim = 0;
            a->facing = -dir;
            world_log(w, "%s#%u collects bedding", a->spr->name, a->id);
        }
        if (s->anim == 0) {
            play_clip(a, "rake");
            if (rng_float(&w->rng) < dt * 0.3f) world_stimulus(w, a->x, a->y, 30, ST_NOISE, 0.2f, 0.5f, me);
            if (a->step_t >= s->dur) { s->anim = 1; s->y = a->step_t; }
            return 0;
        }
        if (s->anim == 1) {
            /* backwards: it keeps facing away from the sett, a few shuffles, a short rest, on again */
            a->facing = -dir;
            float dx = tx - a->x;
            if (fabsf(dx) < 0.6f) { a->x = tx; s->anim = 2; return 0; }
            if (fmodf(a->step_t - s->y, 3.2f) > 2.6f) { play_clip(a, "haul_rest"); return 0; }
            play_clip(a, "haul");
            float spd = (a->spr->clips[a->clip].speed > 0 ? a->spr->clips[a->clip].speed : a->prof.walk * 0.45f) * a->speed_mul;
            float st = sgnf(dx) * fminf(fabsf(dx), spd * dt);
            a->x += st;
            a->moved = st;
            a->nav = NAV_GROUND;
            a->zf = approach(a->zf, (float)p->z, dt * 6.0f);
            a->y = world_ground_at(w, a->x, a->zf);
            return 0;
        }
        a->sett_floor = s->place + 1;
        play_clip(a, "back_in");
        if (!clip_done(a)) return 0;
        a->hidden = 1;
        a->nav = NAV_HIDDEN;
        a->place = s->place;
        p->occupant = me;
        a->fatigue = fmaxf(a->fatigue, 0.7f);
        world_log(w, "%s#%u took its bedding down the sett", a->spr->name, a->id);
        return 1;
    }
    case ST_CHASE: {
        actor_t *o = s->place >= 0 && s->place < w->nact ? &w->act[s->place] : NULL;
        if (!o || !o->alive || o->hidden || o->nav != NAV_GROUND || a->step_t > s->dur) return 1;
        set_anim(a, A_RUN);
        if (in_transition(a)) return 0;
        float dx = o->x - a->x;
        if (fabsf(dx) < 12.0f) return 1;
        a->facing = dx < 0 ? -1 : 1;
        float spd = clip_speed(a, A_RUN, a->prof.run) * a->speed_mul * 0.85f;
        float st = sgnf(dx) * fminf(fabsf(dx), spd * dt);
        a->x += st;
        a->moved = st;
        a->nav = NAV_GROUND;
        a->zf = approach(a->zf, o->zf, dt * 14.0f);
        a->y = world_ground_at(w, a->x, a->zf);
        return 0;
    }
    case ST_BOUND: {
        /* Long leaps: each one gathers, launches off the hind legs, flies along an arc, lands on the front legs.
         * The frames are picked by the leap phase (bob = 0..1), the arc lifts the whole body. It finishes the
         * leap it is in and stops when the next one would overshoot the target. */
        if (a->prof.bound_f[0] < 0) { s->kind = ST_RUNTO; return 0; }        /* no leap frames: it just runs */
        if (first) a->bob = 0;
        set_anim(a, A_RUN);
        a->nav = NAV_GROUND;
        a->path = -1;
        float L = a->prof.bound_len;
        float spd = clip_speed(a, A_RUN, a->prof.run) * a->speed_mul * 1.2f;
        float dx = s->x - a->x;
        a->bob += spd * dt / L;
        if (a->bob >= 1.0f) {
            if (fabsf(dx) < L * 0.6f) {                 /* landed, and no room for another leap */
                a->bob = 0;
                a->ov_frame = 0;
                a->y = world_ground_at(w, a->x, a->zf);
                return 1;
            }
            a->bob -= 1.0f;
        }
        float u = a->bob;
        int air = u >= 0.18f && u < 0.92f;              /* only off the ground does it cover distance fast */
        float st = sgnf(dx) * fminf(fabsf(dx), spd * dt * (air ? 1.3f : 0.35f));
        if (fabsf(dx) > 0.5f) a->facing = dx < 0 ? -1 : 1;
        a->x += st;
        a->moved = air ? 0.0f : st;
        int f = u < 0.18f ? 0 : u < 0.32f ? 1 : u < 0.78f ? 2 : 3;
        a->ov_frame = 1 + a->prof.bound_f[f];
        float lift = (u > 0.2f && u < 0.9f) ? a->prof.bound_h * sinf(3.14159265f * (u - 0.2f) / 0.7f) : 0.0f;
        a->zf = approach(a->zf, (float)s->z, dt * 8.0f);
        a->lane_z = s->z;
        a->y = world_ground_at(w, a->x, a->zf) - lift;
        return 0;
    }
    case ST_ROOT: {
        /* ploughing: slowly along the ground, the snout down (eat = the rooting clip); every few px of the way
         * the snout leaves a patch of turned earth that stays (bob = distance since the last one) */
        set_anim(a, A_EAT);
        if (in_transition(a)) return 0;
        if (first) { a->bob = s->y; }
        float dx = s->x - a->x;
        if (fabsf(dx) < 0.6f) return 1;
        a->facing = dx < 0 ? -1 : 1;
        float spd = a->prof.walk * a->speed_mul * 0.3f;
        float st = sgnf(dx) * fminf(fabsf(dx), spd * dt);
        a->x += st;
        a->moved = st;
        a->nav = NAV_GROUND;
        a->path = -1;
        a->zf = approach(a->zf, (float)s->z, dt * 4.0f);
        a->lane_z = s->z;
        a->bob += fabsf(st);
        if (a->bob >= s->y) {
            a->bob = 0;
            add_rooted(w, a);
            world_stimulus(w, a->x, a->y, 50, ST_NOISE, 0.3f, 0.5f, actor_index(w, a));
        }
        return 0;
    }
    case ST_PURSUE: {
        /* (event) one of a pack running down its quarry: it keeps its place in the row, x px behind it,
         * catching up when it lags, easing off when it gets too close; never turning back. hx = the quarry's
         * pace (smoothed: one standing tick of the quarry must not stop the whole pack), hy = run direction. */
        actor_t *o = s->place >= 0 && s->place < MAX_ACT ? &w->act[s->place] : NULL;
        int valid = o && o->alive && !o->hidden && o->id == (uint32_t)s->anim;
        if (first) { a->hx = 0; a->hy = 0; }
        float dir, v;
        if (!valid) {
            /* the quarry is gone (over the edge): the pack runs on at the same pace until it is off the screen too */
            if (a->hy == 0 || a->x < -40.0f || a->x > (float)w->w + 40.0f) return 1;
            dir = a->hy;
            v = fmaxf(a->hx, 20.0f);
        } else {
            dir = (float)o->facing;
            if (a->hy == 0 && (a->x - o->x) * dir > -4.0f) {
                /* the quarry has not gone by yet (a dhole that was already here): it watches it come, then joins in */
                a->facing = o->x < a->x ? -1 : 1;
                set_anim(a, A_ALERT);
                return 0;
            }
            float base = clip_speed(a, A_RUN, a->prof.run) * a->speed_mul;
            float pace = dt > 0 ? fabsf(o->moved) / dt : 0.0f;
            a->hx = a->hy == 0 ? pace : a->hx + (pace - a->hx) * fminf(1.0f, dt * 2.5f);
            a->hy = dir;
            float slot = o->x - dir * (s->x + 4.0f * sinf(a->ct * 1.9f + s->x));   /* a loose row, not a rigid one */
            float behind = (slot - a->x) * dir;                                    /* > 0: it has to catch up */
            /* too close: it eases off but keeps running (never a run on the spot); the quarry stopped: so does it */
            v = clampf(a->hx + behind * 1.5f, a->hx * 0.5f, base * 1.3f);
            if (v < 6.0f) {
                a->facing = dir < 0 ? -1 : 1;
                set_anim(a, A_ALERT);
                return 0;
            }
            a->zf = approach(a->zf, o->zf + (float)s->z, dt * 10.0f);
            a->lane_z = (int)lroundf(a->zf);
        }
        set_anim(a, A_RUN);
        if (in_transition(a)) return 0;
        a->facing = dir < 0 ? -1 : 1;
        a->x += dir * v * dt;
        a->moved = dir * v * dt;
        a->nav = NAV_GROUND;
        a->path = -1;
        a->y = world_ground_at(w, a->x, a->zf);
        return 0;
    }
    case ST_TUNNEL: {
        if (first) a->hidden = 1;
        float dx = s->x - a->x;
        /* digging speed grows with the distance so that a long tunnel does not take minutes */
        float spd = 9.0f + fminf(fabsf(s->x - a->x), 120.0f) * 0.08f;
        a->zf = approach(a->zf, (float)s->z, dt * 10.0f);
        if (fabsf(dx) > 0.5f || fabsf(a->zf - (float)s->z) > 0.5f) {
            if (fabsf(dx) > 0.5f) {
                a->x += sgnf(dx) * fminf(fabsf(dx), spd * dt);
                a->facing = dx < 0 ? -1 : 1;
            }
            return 0;
        }
        a->lane_z = s->z;
        a->hidden = 0;
        world_log(w, "%s#%u surfaces at x=%d z=%d", a->spr->name, a->id, (int)a->x, s->z);
        a->y = world_ground_at(w, a->x, a->zf);
        add_molehill(w, a);
        return 1;
    }
    case ST_SHELTER: {
        /* lies under the leaves while it rains; a few dry seconds later it comes out */
        place_t *p = &w->place[s->place];
        if (first) {
            a->bob = 0;
            p->occupant = actor_index(w, a);
            world_log(w, "%s#%u shelters from the rain", a->spr->name, a->id);
        }
        set_anim(a, a->step_t < 1.0f ? A_LOOK : A_REST);
        if (weather_at(w, WX_RAIN, p->x) < 0.1f) a->bob += dt;
        else a->bob = 0;
        if ((a->step_t > 8.0f && a->bob > 4.0f) || a->step_t > 400.0f) {
            if (p->occupant == actor_index(w, a)) p->occupant = -1;
            world_log(w, "%s#%u comes out, the rain has stopped", a->spr->name, a->id);
            return 1;
        }
        return 0;
    }
    case ST_HUNT: {
        /* A bird of prey: glides in silence to a point above and to the side of the prey, stoops on it in
         * a straight dive that gets faster and faster, spreads its talons and strikes. A catch disappears
         * into the talons and the owl flaps away over the edge of the screen with it; a miss strikes the
         * empty ground (the mouse has bolted) and pulls up again. */
        actor_t *o = s->place >= 0 && s->place < MAX_ACT ? &w->act[s->place] : NULL;    /* nact shrinks when the last ones die */
        int valid = o && o->alive && !o->hidden && o->nav == NAV_GROUND && o->id == (uint32_t)s->anim;
        int me = actor_index(w, a);
        if (first) {
            a->nav = NAV_AIR;
            a->path = -1;
            a->carry = 0;
            a->hphase = 0;
            a->hx = 0;                                                      /* approach: the side it comes from (chosen once) */
            a->hy = 0;
            a->bob = 0;
            a->mask_place = 0;
        }
        a->bob += dt;
        if (a->hphase < 2 && !valid) { a->hphase = 3; a->bob = 0; s->z = 0; }       /* the prey is gone: give up */
        if (a->hphase == 0) {
            set_anim(a, A_MOVE);
            if (a->hx == 0) {                                               /* the side it comes from: its own, if that is on screen */
                a->hx = a->x < o->x ? -1.0f : 1.0f;
                float sx = o->x + a->hx * 58.0f;
                if (sx < 14.0f || sx > (float)w->w - 14.0f) a->hx = -a->hx;
            }
            float ax = clampf(o->x + a->hx * 58.0f, 14.0f, (float)w->w - 14.0f), ay = fmaxf(8.0f, o->y - 54.0f);
            float dx = ax - a->x, dy = ay - a->y, d = sqrtf(dx * dx + dy * dy);
            /* it looks where it flies; only close to the approach point does it turn to the prey */
            a->facing = fabsf(dx) > 12.0f ? (dx < 0 ? -1 : 1) : (o->x < a->x ? -1 : 1);
            a->zf = approach(a->zf, (float)cruise_z(w), dt * 14.0f);
            if (d < 3.0f || a->bob > 14.0f) { a->hphase = 1; a->bob = 0; a->hx = 0; return 0; }
            float spd = a->prof.walk * 1.2f * a->speed_mul, st = fminf(d, spd * dt);
            a->x += dx / d * st;
            a->y += dy / d * st + sinf(a->bob * 3.0f) * 0.1f * spd * dt;
            return 0;
        }
        if (a->hphase == 1) {
            float f = o->x < a->x ? -1.0f : 1.0f;
            float px = (a->hy > 0 && !s->z) ? a->hx : o->x;               /* a miss aims at where the prey WAS */
            float tx = px - f * HUNT_TALON_DX;
            float ty = (a->hy > 0 && !s->z ? world_ground_at(w, px, o->zf) : o->y) - HUNT_TALON_DY;
            float dx = tx - a->x, dy = ty - a->y, d = sqrtf(dx * dx + dy * dy);
            a->facing = f < 0 ? -1 : 1;
            a->zf = approach(a->zf, o->zf + 2.0f, dt * 30.0f);
            set_anim(a, A_SWOOP);
            if (d < 50.0f && !a->hy) {
                a->hy = 1;
                a->hx = o->x;
                if (s->z) {                                               /* it does not notice anything: it freezes at most */
                    plan_clear(o);
                    push_anim(o, A_FREEZE, 3.0f);
                } else {
                    o->fear = fmaxf(o->fear, 0.95f);                      /* it spots the owl: bolts */
                }
                world_log(w, "%s#%u stoops on %s#%u", a->spr->name, a->id, o->spr->name, o->id);
            }
            float spd = fminf(45.0f + 90.0f * a->bob, 115.0f), st = fminf(d, spd * dt);
            if (d > 0.01f) { a->x += dx / d * st; a->y += dy / d * st; }
            if (d < 2.5f || a->bob > 3.5f) {
                a->hphase = 2;                                            /* from here on the talons' target is fixed */
                a->bob = 0;
                a->hx = tx;
                a->hy = ty;
            }
            return 0;
        }
        if (a->hphase == 2) {
            /* the talons close (the prey slot may already be trimmed away after a catch: it is not used here) */
            set_anim(a, A_STRIKE);
            a->x = approach(a->x, a->hx, dt * 60.0f);
            a->y = approach(a->y, a->hy, dt * 60.0f);
            if (a->bob - dt <= 0.0f) {
                a->hunger = 0.0f;
                if (s->z && valid) {
                    a->carry = 1;
                    world_log(w, "%s#%u catches %s#%u", a->spr->name, a->id, o->spr->name, o->id);
                    world_stimulus(w, o->x, o->y, 70, ST_NOISE, 0.5f, 0.8f, me);
                    remove_actor(w, o);
                } else {
                    s->z = 0;
                    world_log(w, "%s#%u misses", a->spr->name, a->id);
                    world_stimulus(w, a->x, a->y, 60, ST_NOISE, 0.4f, 0.8f, me);
                }
            }
            if (a->bob >= 0.3f) { a->hphase = 3; a->bob = 0; }
            return 0;
        }
        /* phase 3: with the catch it climbs away over the edge of the screen; empty-handed it pulls up */
        if (a->carry) {
            set_anim(a, A_CARRY);
            float ex = a->x < (float)w->w * 0.5f ? -40.0f : (float)w->w + 40.0f;
            float dx = ex - a->x, climb = 0.55f * fabsf(dx);
            float ey = fmaxf(-40.0f, a->y - climb), dy = ey - a->y, d = sqrtf(dx * dx + dy * dy);
            a->facing = dx < 0 ? -1 : 1;
            a->zf = approach(a->zf, (float)cruise_z(w), dt * 14.0f);
            float spd = a->prof.walk * 1.15f * a->speed_mul, st = fminf(d, spd * dt);
            a->x += dx / d * st;
            a->y += dy / d * st + sinf(a->bob * 4.0f) * 0.1f * spd * dt;
            if (a->x < -20.0f || a->x > (float)w->w + 20.0f || a->y < -25.0f) {
                world_log(w, "%s#%u flies off with its catch", a->spr->name, a->id);
                remove_actor(w, a);
                return 1;
            }
            return 0;
        }
        set_anim(a, A_MOVE);
        a->zf = approach(a->zf, (float)cruise_z(w), dt * 14.0f);
        a->x += (float)a->facing * 30.0f * dt;
        a->y -= 38.0f * dt;
        return a->bob > 1.3f || a->y < 6.0f;
    }
    case ST_MEET: {
        /* nose to nose: it waits (at most a few seconds) until the other one stands in front of it at its own meet
         * step, then both sniff together; when the other one has gone on (or is gone) it goes on too */
        actor_t *o = s->place >= 0 && s->place < w->nact ? &w->act[s->place] : NULL;
        if (!o || !o->alive || o->hidden || (o->id & 0xffff) != (uint32_t)s->anim) return 1;
        if (fabsf(o->x - a->x) > 0.5f) a->facing = o->x < a->x ? -1 : 1;
        int there = o->step < o->nplan && o->plan[o->step].kind == ST_MEET &&
                    fabsf(o->x - a->x) < (float)(a->prof.head_dx + o->prof.head_dx) + 8.0f;
        if (!there) {
            if (s->y > 0) return 1;                     /* they have sniffed, the other one goes on */
            set_anim(a, A_IDLE);
            return a->step_t > 8.0f;
        }
        set_anim(a, A_SNIFF);
        s->y += dt;
        return s->y >= s->dur;
    }
    case ST_DESPAWN:
        world_log(w, "%s#%u left", a->spr->name, a->id);
        remove_actor(w, a);
        return 1;
    }
    return 1;
}


/* ------------------------------------------------------------------ */
/* two creatures meet (M7)                                             */
/* ------------------------------------------------------------------ */

/* calm enough to stop for a meeting */
static int meet_free(const world_t *w, const actor_t *a)
{
    if (!a->alive || a->hidden || a->scripted || a->nav != NAV_GROUND || a->path >= 0 || a->meat ||
        in_transition(a) || a->fear > 0.25f || a->meet_cool > 0)
        return 0;
    if (a->x < 24.0f || a->x > (float)w->w - 24.0f) return 0;
    return a->intent == IN_WANDER || a->intent == IN_FORAGE || a->intent == IN_SNIFF || a->intent == IN_LOOK ||
           a->intent == IN_PASS;
}

/* The nearest creature it meets (" badger " in its `meets`) that is free too, close enough and in a row not far
 * from its own; -1 = none. */
static int meet_partner(world_t *w, actor_t *a)
{
    char key[NF_NAME + 2];
    int best = -1;
    float bd = 80.0f;
    for (int i = 0; i < w->nact; i++) {
        actor_t *o = &w->act[i];
        if (o == a || !meet_free(w, o)) continue;
        snprintf(key, sizeof key, " %s ", o->spr->name);
        if (!strstr(a->prof.meets, key)) continue;
        if (abs(o->lane_z - a->lane_z) > 14) continue;
        float d = fabsf(o->x - a->x);
        if (d < bd && d > 6.0f) { bd = d; best = i; }
    }
    return best;
}

/* One side of the meeting: notices the other (ears up), walks up to it nose to nose in the shared row, sniffs it
 * (ST_MEET, both together), then: 0 = they part, each walks off the way it came; 1 = this one gives way (alert, then
 * it trots off); 2 = the other one gives way (this one watches it go); 3 = a tense moment, both stiff, then the
 * one that gives way runs off further. */
static void meet_plan(world_t *w, actor_t *a, actor_t *o, float xm, int zm, float sniff, int outcome, int yields)
{
    float dir = o->x < a->x ? -1.0f : 1.0f;          /* where the other one is */
    int z0 = a->lane_z;
    plan_clear(a);
    a->intent = IN_MEET;
    a->intent_age = 0;
    a->target = actor_index(w, o);
    step_t *s = plan_push(a, ST_FACE);
    if (s) s->x = o->x;
    push_anim(a, A_ALERT, rng_range(&w->rng, 0.6f, 1.3f));
    /* straight up to it (no pauses on the way), then into the shared row: noses at one height */
    s = plan_push(a, ST_MOVE);
    if (s) { s->x = xm - dir * (float)(a->prof.head_dx + 1); s->z = zm; }
    s = plan_push(a, ST_DEPTH);
    if (s) { s->z = zm; s->dur = 0.5f; }
    s = plan_push(a, ST_FACE);
    if (s) s->x = xm;
    s = plan_push(a, ST_MEET);
    if (s) { s->place = actor_index(w, o); s->anim = (int)(o->id & 0xffff); s->dur = sniff; s->y = 0; }
    float away = clampf(a->x - dir * rng_range(&w->rng, 30.0f, 55.0f), -20.0f, (float)w->w + 20.0f);
    if (outcome == 0) {
        push_anim(a, A_LOOK, rng_range(&w->rng, 0.6f, 1.4f));
        plan_ground_move(w, a, away, 0, z0);
    } else if (yields) {
        push_anim(a, A_ALERT, outcome == 3 ? rng_range(&w->rng, 1.5f, 2.5f) : rng_range(&w->rng, 0.4f, 0.9f));
        float dest = outcome == 3 ? away - dir * 40.0f : away - dir * 15.0f;
        plan_ground_move(w, a, clampf(dest, -30.0f, (float)w->w + 30.0f), 1, z0);
    } else {
        if (outcome == 3) push_anim(a, A_ALERT, rng_range(&w->rng, 1.5f, 2.5f));
        push_anim(a, A_LOOK, rng_range(&w->rng, 1.5f, 3.0f));      /* watches it go, then goes its own way */
    }
    a->meet_cool = rng_range(&w->rng, 120.0f, 240.0f);
}

static void start_meet(world_t *w, actor_t *a, actor_t *o)
{
    float xm = clampf((a->x + o->x) * 0.5f, 30.0f, (float)w->w - 30.0f);
    int zm = (a->lane_z + o->lane_z) / 2;
    float sniff = rng_range(&w->rng, 2.0f, 4.0f);
    float u = rng_float(&w->rng);
    int outcome = u < 0.45f ? 0 : u < 0.8f ? 1 : 3;
    /* who gives way: the more fearful one (between equals either) */
    int a_yields = a->prof.fear != o->prof.fear ? a->prof.fear > o->prof.fear : rng_chance(&w->rng, 0.5f);
    meet_plan(w, a, o, xm, zm, sniff, outcome, a_yields);
    meet_plan(w, o, a, xm, zm, sniff, outcome, !a_yields);
    const actor_t *y = a_yields ? a : o;
    if (outcome == 0) world_log(w, "%s#%u and %s#%u sniff each other and part", a->spr->name, a->id, o->spr->name, o->id);
    else world_log(w, "%s#%u and %s#%u sniff each other, %sthe %s gives way", a->spr->name, a->id, o->spr->name, o->id,
                   outcome == 3 ? "a tense moment, " : "", y->spr->name);
}

void actor_set_intent(world_t *w, actor_t *a, int intent) { plan_intent(w, a, intent); }

void actor_script(world_t *w, actor_t *a, int intent, const step_t *steps, int n)
{
    /* it lets go of whatever it held (a hideout, a shelter, a spot on a branch) */
    int me = actor_index(w, a);
    for (int i = 0; i < w->nplace; i++)
        if (w->place[i].occupant == me) w->place[i].occupant = -1;
    a->place = -1;
    plan_clear(a);
    if (n > MAX_PLAN) n = MAX_PLAN;
    memcpy(a->plan, steps, sizeof(step_t) * (size_t)n);
    a->nplan = n;
    a->intent = intent;
    a->intent_age = 0;
    a->fear = 0;
    a->scripted = 1;
}

void actor_update(world_t *w, actor_t *a, float dt)
{
    a->ct += dt;
    if (a->hold) {
        /* an event holds it: it hangs in the air, bobbing a little, and keeps lighting its surroundings */
        a->bob += dt * 2.0f;
        a->y += cosf(a->bob) * 1.2f * dt;
        if (sprite_has_tag(a->spr, "glow")) world_stimulus(w, a->x, a->y, 70, ST_GLOW, 0.5f, 0.4f, actor_index(w, a));
        return;
    }
    if (a->clip_after && a->ct >= clip_duration(&a->spr->clips[a->clip])) {
        int next = a->clip_after - 1;
        a->clip_after = 0;
        /* an _out followed by the target's _in */
        const char *nm = a->spr->clips[next].name;
        size_t nl = strlen(nm);
        if (nl > 3 && strcmp(nm + nl - 3, "_in") == 0) {
            char base[NF_NAME];
            snprintf(base, sizeof base, "%.*s", (int)(strlen(nm) - 3), nm);
            int b = sprite_clip_index(a->spr, base);
            if (b >= 0) a->clip_after = 1 + b;
        }
        a->clip = next;
        a->ct = 0;
    }
    a->intent_age += dt;
    a->moved = 0;
    a->hunger = fminf(1.0f, a->hunger + dt * 0.01f);
    a->fatigue = fminf(1.0f, a->fatigue + dt * 0.006f);
    a->boredom = fminf(1.0f, a->boredom + dt * 0.008f);

    if (!a->scripted) perceive(w, a, dt);

    /* a predator spreads danger, a firefly spreads light */
    if (!a->hidden) {
        if (a->prof.scares[0]) {
            /* a predator is frightening by what it does: resting it is barely noticed (the prey lets it
             * come close), walking a bit more, running / chasing it scares from afar */
            int fast = a->anim == A_RUN || (a->step < a->nplan &&
                       (a->plan[a->step].kind == ST_CHASE || a->plan[a->step].kind == ST_RUNTO ||
                        a->plan[a->step].kind == ST_PURSUE));
            int moving = a->anim == A_MOVE;
            float r = fast ? 110.0f : moving ? 50.0f : 35.0f;
            float k = fast ? 1.0f : moving ? 0.6f : 0.5f;
            if (a->intent == IN_FROLIC && !fast) { r = 25.0f; k = 0.3f; }
            if (a->prof.aura > 0) { r = a->prof.aura; k = 0.9f; }     /* awe: felt from afar, even standing still */
            world_stimulus(w, a->x, a->y, r, ST_DANGER, k, 0.4f, actor_index(w, a));
        }
        if (sprite_has_tag(a->spr, "glow")) world_stimulus(w, a->x, a->y, 70, ST_GLOW, 0.5f, 0.4f, actor_index(w, a));
    }

    /* curiosity never sleeps completely: even while scratching, resting or sniffing it may notice
     * a creature it likes to chase and dash after it (about a 25 % chance per few-second activity) */
    if (a->prof.chases[0] && !a->scripted && a->nav == NAV_GROUND && !a->hidden && !in_transition(a) &&
        a->intent != IN_CHASE && a->intent != IN_FLEE && a->intent != IN_HIDE && a->intent != IN_LEAVE &&
        a->intent != IN_EMERGE &&           /* first out of its hideout: it would chase unseen behind the log */
        a->intent != IN_MEET && a->fear < 0.3f) {
        int asleep = a->intent == IN_REST || a->intent == IN_SHELTER;     /* lying under the leaves too */
        float rate = (asleep ? 0.012f : 0.09f) * (0.5f + a->prof.curiosity);
        if (rng_float(&w->rng) < rate * dt && chase_target(w, a, (float)w->w) >= 0) {
            world_log(w, "%s#%u notices something!", a->spr->name, a->id);
            plan_intent(w, a, IN_CHASE);
        }
    }

    /* a wary grazer: now and then the head comes up from the grass, the ears turn, it listens … and either grazes
     * on, or bolts in a few long leaps and looks back from a safer distance */
    if (a->prof.wary > 0 && !a->scripted && a->nav == NAV_GROUND && !a->hidden && !in_transition(a) &&
        a->step < a->nplan && a->plan[a->step].kind == ST_ANIM && a->plan[a->step].anim == A_EAT &&
        a->step_t > 1.0f && rng_float(&w->rng) < 0.12f * a->prof.wary * dt) {
        float L = a->prof.bound_len;
        int leaps = rng_between(&w->rng, 3, 4);
        if (a->prof.bound_f[0] >= 0 && rng_chance(&w->rng, 0.3f + a->fear)) {
            float dir = rng_chance(&w->rng, 0.5f) ? -1.0f : 1.0f;
            float room = dir > 0 ? (float)w->w - 20.0f - a->x : a->x - 20.0f;
            if (room < L * 2.0f) dir = -dir;
            float tx = clampf(a->x + dir * L * (float)leaps, 20.0f, (float)w->w - 20.0f);
            plan_clear(a);
            a->intent = IN_FLEE;
            a->intent_age = 0;
            push_anim(a, A_ALERT, rng_range(&w->rng, 1.2f, 2.5f));
            step_t *b = plan_push(a, ST_BOUND);
            if (b) { b->x = tx; b->z = a->lane_z; }
            b = plan_push(a, ST_FACE);                  /* looks back where it came from */
            if (b) b->x = a->x;
            push_anim(a, A_ALERT, rng_range(&w->rng, 1.5f, 3.5f));
            world_log(w, "%s#%u lifts its head … and bolts!", a->spr->name, a->id);
        } else {
            step_t st[1];
            memset(st, 0, sizeof st);
            st[0].kind = ST_ANIM; st[0].anim = A_ALERT; st[0].dur = rng_range(&w->rng, 1.5f, 4.0f); st[0].place = -1;
            plan_interrupt(a, st, 1);
            world_log(w, "%s#%u lifts its head and listens", a->spr->name, a->id);
        }
    }

    /* two creatures that meet (a fox and a badger): one of them notices the other close by and they come together
     * nose to nose */
    if (a->meet_cool > 0) a->meet_cool -= dt;
    if (a->prof.meets[0] && meet_free(w, a) && rng_float(&w->rng) < 0.12f * (0.5f + a->prof.curiosity) * dt) {
        int o = meet_partner(w, a);
        if (o >= 0) start_meet(w, a, &w->act[o]);
    }

    /* rain starts: a creature that dislikes it breaks off a calm activity and heads for the leaves */
    if (a->prof.shelter && !a->scripted && a->nav == NAV_GROUND && !a->hidden && !in_transition(a) &&
        a->intent != IN_SHELTER && a->intent != IN_FLEE && a->intent != IN_HIDE && a->intent != IN_VANISH &&
        a->intent != IN_CHASE && a->intent != IN_LEAVE && a->fear < 0.4f &&
        weather_at(w, WX_RAIN, a->x) > 0.3f && rng_float(&w->rng) < 0.3f * dt && find_shelter(w, a, 400.0f) >= 0) {
        world_log(w, "%s#%u: rain!", a->spr->name, a->id);
        plan_intent(w, a, IN_SHELTER);
    }

    /* a bird of prey in its hollow or on a branch may spot something below and go for it */
    if (a->prof.hunts[0] && !a->scripted && !a->hidden && a->intent != IN_HUNT && a->step < a->nplan) {
        int kind = a->plan[a->step].kind;
        int in_hollow = a->place >= 0 && kind == ST_HOLLOW && a->step_t > 5.0f;
        int on_perch = a->nav == NAV_PERCH && a->place < 0 && kind == ST_ANIM && a->intent == IN_PERCH;
        if ((in_hollow || on_perch) && rng_float(&w->rng) < 0.05f * dt * (0.5f + a->hunger) &&
            hunt_target(w, a) >= 0) {
            if (in_hollow) {
                /* bursts out of the opening: the head stays where the eyes were */
                place_t *hp = &w->place[a->place];
                hp->occupant = -1;
                a->place = -1;
                a->mask_place = 0;
                a->nav = NAV_AIR;
                a->zf = (float)cruise_z(w);
                a->x -= (float)a->facing * 6.0f;
                a->y += 4.0f;
            }
            plan_intent(w, a, IN_HUNT);
        }
    }

    if (a->step >= a->nplan) {
        a->scripted = 0;                        /* the event's plan is over (normally it ends by leaving) */
        choose_intent(w, a);
    }
    if (!a->alive) return;
    if (a->step < a->nplan) {
        a->step_t += dt;
        if (exec_step(w, a, &a->plan[a->step], dt)) {
            a->step++;
            a->step_t = 0;
            a->step_init = 0;
        }
    }
    /* the hollow mask only belongs to entering / leaving / peeking / sitting in a hollow */
    if (a->mask_place && (a->step >= a->nplan || (a->plan[a->step].kind != ST_ENTER &&
        a->plan[a->step].kind != ST_EXIT && a->plan[a->step].kind != ST_PEEK && a->plan[a->step].kind != ST_HOLLOW)))
        a->mask_place = 0;
    /* the sett's floor only cuts it off while it goes in or out of the sett */
    if (a->sett_floor && (a->step >= a->nplan || (a->plan[a->step].kind != ST_ENTER &&
        a->plan[a->step].kind != ST_EXIT && a->plan[a->step].kind != ST_PEEK && a->plan[a->step].kind != ST_BEDDING)))
        a->sett_floor = 0;
    /* leap frames belong to ST_BOUND only (an interrupted leap must not leave the deer frozen in mid-air) */
    int leaping = a->step < a->nplan && a->plan[a->step].kind == ST_BOUND;
    if (a->ov_frame && !leaping) a->ov_frame = 0;
    /* on the ground the screen row follows the depth (depth changes walk forward / back) */
    if (a->nav == NAV_GROUND && !a->hidden && a->path < 0 && !leaping)
        a->y = approach(a->y, world_ground_at(w, a->x, a->zf), dt * 30.0f);
    if (a->meat) meat_follow(w, a);
}

/* ------------------------------------------------------------------ */
/* spawn                                                                */
/* ------------------------------------------------------------------ */

static actor_t *alloc_actor(world_t *w)
{
    for (int i = 0; i < w->nact; i++)
        if (!w->act[i].alive) return &w->act[i];
    if (w->nact >= MAX_ACT) return NULL;
    return &w->act[w->nact++];
}

int actor_spawn(world_t *w, const char *species, float x, float y, int nav, int lane_z)
{
    sprite_t *s = lib_find(w->lib, species);
    if (!s) return -1;
    actor_t *a = alloc_actor(w);
    if (!a) return -1;
    memset(a, 0, sizeof *a);
    a->alive = 1;
    a->spr = s;
    profile_parse(s, &a->prof);
    a->x = x; a->y = y;
    a->zf = (float)lane_z;
    a->lane_z = lane_z;
    a->nav = nav;
    if (nav == NAV_GROUND) a->y = world_ground_at(w, x, (float)lane_z);
    a->place = -1;
    a->target = -1;
    a->path = -1;
    a->facing = x < (float)w->w / 2 ? 1 : -1;
    a->speed_mul = rng_range(&w->rng, 0.85f, 1.15f);
    a->hunger = rng_range(&w->rng, 0.2f, 0.7f);
    a->fatigue = rng_range(&w->rng, 0.0f, 0.3f);
    a->id = w->next_id++;
    set_anim(a, A_IDLE);
    if (a->prof.burrow) {
        /* mole: immediately emerges from the ground, out of a fresh molehill */
        a->intent = IN_EMERGE;
        if (nav == NAV_GROUND) add_molehill(w, a);
        push_anim(a, A_APPEAR, -1.0f);
    }
    w->population++;
    world_log(w, "%s#%u arrives", s->name, a->id);
    return actor_index(w, a);
}

int actor_spawn_hidden(world_t *w, const char *species, int place)
{
    if (place < 0 || place >= w->nplace) return -1;
    place_t *p = &w->place[place];
    int i = actor_spawn(w, species, p->x, p->y, NAV_HIDDEN, w->ground_z + 4);
    if (i < 0) return -1;
    actor_t *a = &w->act[i];
    a->hidden = 1;
    a->place = place;
    a->zf = (float)p->z;
    p->occupant = i;
    return i;
}
