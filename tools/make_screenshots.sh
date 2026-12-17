#!/bin/sh
# make_screenshots.sh — renders the README images (docs/images) headlessly from the program itself.
# Needs: ImageMagick (magick) and ffmpeg. Run from the repository root after `make`.
#   sh tools/make_screenshots.sh            # everything
#   sh tools/make_screenshots.sh biomes     # just the biome stills (also: hero creatures weather events sheets)
set -e
NF=./nightfall
# every image uses the same lush foreground: density 1, spread 1, z-spread 3 (down to the bottom edge); a few creature
# gifs use sparse grass (LOW) so that a small animal is not hidden in it
GRASS="--grass-density 1 --grass-spread 1 --grass-zspread 3"
LOW="--grass-density 0.3 --grass-spread 1 --grass-zspread 3"
OUT=${OUT:-docs/images}
TMP=${TMPDIR:-/tmp}/nightfall-shots.$$
mkdir -p "$OUT" "$TMP"
trap 'rm -rf "$TMP"' EXIT
WHAT=${1:-all}
want() { [ "$WHAT" = all ] || [ "$WHAT" = "$1" ]; }

# still: name biome seed warm-up [extra args...]
still() {
    name=$1; biome=$2; seed=$3; t=$4; shift 4
    $NF $GRASS --snap "$TMP/$name.ppm" --seed "$seed" --time "$t" --width 200 --shot-scale 5 --biome "$biome" "$@" >/dev/null
    magick "$TMP/$name.ppm" "$OUT/$name.png"
}

# gif: name biome seed warm-up seconds fps cropW cropH follow pixel-scale [extra args...]
# (PLAY=N plays the frames back at N fps instead of the recorded rate; GR=... other grass settings; the camera follows the
# first creature called $follow; empty = fixed camera)
gif() {
    name=$1; biome=$2; seed=$3; t=$4; secs=$5; fps=$6; cw=$7; ch=$8; follow=$9; ss=${10}; shift 10
    d="$TMP/$name"; rm -rf "$d"; mkdir -p "$d"
    $NF ${GR:-$GRASS} --snap /dev/null --seed "$seed" --time "$t" --width 200 --biome "$biome" \
        --record "$d" --record-time "$secs" --record-fps "$fps" --crop "$cw" "$ch" \
        ${follow:+--follow "$follow"} --shot-scale "$ss" "$@" >/dev/null
    ffmpeg -loglevel error -y -framerate "${PLAY:-$fps}" -i "$d/f%04d.ppm" \
        -vf "split[a][b];[a]palettegen=max_colors=112:stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=5:diff_mode=rectangle" \
        -loop 0 "$OUT/$name.gif"
}

if want biomes; then
    still biome-oak    oak_wood    5 40
    still biome-taiga  taiga       2 40
    still biome-birch  birch_grove 2 40
    still biome-swamp  swamp       4 40 --spawn frog --spawn salamander
    still biome-pine   pine_rocks  2 40
    still biome-beech  beech_hall  3 40
fi

if want hero; then
    # under the moon an owl flies across, a fox sits, a badger snuffles, a hedgehog, a squirrel on the trunk
    gif hero oak_wood 2 42 10 8 200 84 "" 4 --spawn fox --spawn badger --spawn rabbit --spawn hedgehog --weather clear
fi

# The moments below were found by scanning the --snap log over many seeds for an event ("hedgehog#N rolls up", "fox#N
# and badger#M sniff each other", "deer#N lifts its head" ...) and starting the recording a few seconds before it.
# They depend on the grass settings (GRASS / LOW) and on the behaviour code: after a change, scan again.
if want creatures; then
    W="--weather clear"
    gif dhole    pine_rocks  16 4.3  12 10 110 64 dhole    4 $W --spawn-rate dhole=0 --spawn dhole --spawn dhole --spawn dhole --spawn rabbit --spawn mouse
    gif owl      beech_hall  21 2.3  14 10 110 64 owl      4 $W --spawn-rate owl=0 --spawn owl
    gif squirrel oak_wood    18 14.5 14 10 110 64 squirrel 4 $W --spawn-rate squirrel=0 --spawn squirrel
    GR=$LOW gif fox-badger oak_wood 19 8.7 10 10 130 64 fox 4 $W --spawn-rate fox=0 badger=0 --spawn fox --spawn badger
    gif badger   birch_grove 29 39.1 10 10 110 64 badger   4 $W --spawn-rate badger=0 --spawn badger
    GR=$LOW gif hedgehog birch_grove 35 12.1 14 10 84 56 hedgehog 5 $W --spawn-rate hedgehog=0 fox=0 --spawn hedgehog --spawn fox
    gif wildcat  oak_wood    10 5.4  9  10 130 64 wildcat  4 $W --spawn-rate wildcat=0 --spawn wildcat --spawn rabbit --spawn mouse --spawn mouse
    GR=$LOW gif weasel oak_wood 13 4.8 9 10 84 48 weasel 5 $W --spawn-rate weasel=0 --spawn weasel --spawn mouse --spawn mouse
    gif deer     beech_hall  26 3.5  12 10 140 84 deer     3 $W --spawn-rate deer=0 --spawn deer
fi

if want weather; then
    # the six weather patterns side by side: the same scene (seed 4, swamp), only the weather differs
    for p in clear mist fog drizzle rain rainfog; do
        $NF $GRASS --snap "$TMP/w_$p.ppm" --seed 4 --time 20 --width 200 --shot-scale 3 --biome swamp --weather $p >/dev/null
    done
    magick montage -font DejaVu-Sans -pointsize 18 -fill '#cfd8d4' -background '#06090a' \
        -label clear "$TMP/w_clear.ppm" -label mist "$TMP/w_mist.ppm" -label fog "$TMP/w_fog.ppm" \
        -label drizzle "$TMP/w_drizzle.ppm" -label rain "$TMP/w_rain.ppm" -label 'rain + fog' "$TMP/w_rainfog.ppm" \
        -tile 2x3 -geometry 600x+4+4 "$OUT/weather-patterns.png"
    # rain: the front comes in from the right, first single drops, then thicker; a dhole pack (seed 3 swamp) runs
    # under the hosta leaves
    gif weather-rain swamp 3 0 24 12 200 84 "" 2 --spawn-rate dhole=0 --spawn dhole --spawn dhole --weather-in rain
    # fog at its natural pace: the 80 s while the front crosses the middle of the screen (it starts entering at ~3 min);
    # before that there is nothing to see, after it the screen is just evenly grey
    gif weather-fog swamp 4 230 80 8 200 84 "" 2 --weather-in fog
fi

if want events; then
    # the owl hunt: sits, glides, stoops among the rabbits, strikes and flies off with the mouse (the whole height of the
    # scene, so the camera does not jump with the stoop)
    gif owl-hunt birch_grove 24 3.9 8 15 140 96 owl 3 --spawn-rate owl=0 --spawn owl --spawn mouse --spawn mouse \
        --spawn mouse --weather clear
    # far back between the trees: a roe herd with a buck (one barks, they bound away) and a brown bear
    gif roe  birch_grove 3 28.7 13 10 140 60 roe  4 --event roe --weather clear
    gif bear swamp       6 0    8  10 150 64 bear 4 --event bear --weather clear
fi

if want sheets; then
    $NF --sheet "$TMP/sheet.ppm" --filter creature --scale 3 --width 1100 >/dev/null
    magick "$TMP/sheet.ppm" -fuzz 2% -trim +repage -bordercolor '#06090a' -border 12 "$OUT/creatures-sheet.png"
    $NF --sheet "$TMP/g1.ppm" --filter dhole --scale 4 --width 700 >/dev/null
    $NF --sheet "$TMP/g2.ppm" --filter dhole --scale 4 --width 700 --depth >/dev/null
    magick "$TMP/g1.ppm" "$TMP/g2.ppm" -background '#0a0e10' -append "$OUT/gallery.png"
    NF_DEBUG=1 $NF $GRASS --snap "$TMP/pg.ppm" --seed 3 --time 30 --width 200 --shot-scale 5 --biome oak_wood \
        --spawn squirrel --spawn owl --spawn rabbit >/dev/null
    magick "$TMP/pg.ppm" "$OUT/playground.png"
fi
echo "done: $OUT"
