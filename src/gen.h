/* gen.h — procedural shape generators (plants, environment, small lights)
 *
 * Each generator fills a sprite from a seed: frames with per-pixel depth z,
 * animation clips (wind = param clip "sway", rustle, opening …)
 * and properties (interaction points "point.*", climbing lanes …).
 */
#ifndef NF_GEN_H
#define NF_GEN_H

#include "sprite.h"

/* Registers all generators in the library (with their default seed). */
void gen_register_all(library_t *lib, uint64_t seed);

/* Height of the generated trunks, background trees and moonbeams (128 = normal, taller for tall windows). */
void gen_set_tree_height(int h);

/* Thickness of the generated trunks: 1 = normal; a tree in a row further back is thinner (0.4 …), a trunk close to
 * the camera thicker (… 2). Hollows only on trunks of at least 0.8. */
void gen_set_tree_scale(float s);

/* Size of the next sky seen through a gap in the canopy ("sky_gap"), of the far forest edge across a clearing
 * ("treeline") and of the moonlit patch on its ground ("moonpool", width only); moon = 1: the moon hangs in that
 * piece of sky; conifer = 0..1: the share of pointed crowns in the treeline. */
void gen_set_clearing(int w, int h, int moon, float conifer);

/* Longest fallen tree ("fallen*") the next one may be (px; a narrow screen gets shorter ones). */
void gen_set_fallen_max(int len);

#endif
