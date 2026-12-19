"""Reusable, locally rendered 2D cutout character animation for SYSTEMA ULTIMUM.

This is actual articulated character animation (limbs, poses, movement, effects and
scene changes), not a slideshow or Ken-Burns treatment. Assets are deterministic
vector-like puppets rendered with Pillow; no per-shot image API calls are required.
"""
from __future__ import annotations

import math
import os
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ALLOWED_ACTIONS = {"idle", "talk", "walk", "run", "attack", "cast", "hit", "victory", "point", "fall"}
ALLOWED_BACKGROUNDS = {"castle", "cathedral", "dungeon", "treasury", "battlefield", "crypt", "village", "forge", "war_factory", "siege_engine"}
CHARACTERS = {
    "ruin": "undead", "morrow": "undead", "vex": "undead", "ashen warden": "undead",
    "radiant champion": "knight", "holy knight": "knight", "grand inquisitor": "knight",
    "saint aurelia": "maiden", "holy maiden": "maiden",
    "princess": "princess", "divine administrator": "knight",
}


def _clamp(value, low=0.0, high=1.0):
    return max(low, min(high, float(value)))


def _name_key(value):
    name = " ".join(str(value or "").strip().lower().split())
    return name[4:] if name.startswith("the ") else name


def _character_kind(character):
    # Faction identity is derived from the canonical character name, never
    # trusted from model-supplied metadata (prevents Ruin being recolored holy).
    name = _name_key(character.get("name"))
    if name in CHARACTERS:
        return CHARACTERS[name]
    raise ValueError(f"Unknown recurring animation character: {character.get('name')!r}")


def normalize_scene(scene):
    if not isinstance(scene, dict):
        raise ValueError("Every animation scene must be an object")
    animation = scene.get("animation") or {}
    if not isinstance(animation, dict):
        raise ValueError("Scene animation must be an object")
    background = _name_key(animation.get("background") or "battlefield")
    if background not in ALLOWED_BACKGROUNDS:
        background = "battlefield"
    raw_characters = animation.get("characters") or []
    if not isinstance(raw_characters, list):
        raise ValueError("Scene animation characters must be a list")
    characters = []
    for index, item in enumerate(raw_characters[:4]):
        if not isinstance(item, dict):
            continue
        action = _name_key(item.get("action") or "idle").replace(" ", "_")
        aliases = {"swing": "attack", "slash": "attack", "spell": "cast", "casting": "cast",
                   "speaking": "talk", "running": "run", "walking": "walk", "standing": "idle"}
        action = aliases.get(action, action)
        if action not in ALLOWED_ACTIONS:
            action = "idle"
        position = _name_key(item.get("position") or ("left" if index == 0 else "right"))
        if position not in {"left", "center", "right"}:
            position = "center"
        try:
            scale = _clamp(item.get("scale", 0.82), 0.55, 1.15)
        except (TypeError, ValueError):
            scale = 0.82
        characters.append({
            "name": str(item.get("name") or ("Ruin" if index == 0 else "Radiant Champion"))[:80],
            "kind": _character_kind(item),
            "action": action,
            "position": position,
            "scale": scale,
            "emotion": str(item.get("emotion") or "determined")[:40],
            "face_covering": "sealed_eerie_mask",
        })
    if not characters:
        characters = [
            {"name": "Ruin", "kind": "undead", "action": "cast", "position": "left", "scale": 0.86, "emotion": "menacing"},
            {"name": "Radiant Champion", "kind": "knight", "action": "attack", "position": "right", "scale": 0.82, "emotion": "righteous"},
        ]
    try:
        duration = float(animation.get("duration_seconds") or 5.0)
    except (TypeError, ValueError):
        duration = 5.0
    if not math.isfinite(duration):
        duration = 5.0
    return {
        "background": background,
        "characters": characters,
        "effects": [str(x)[:40].lower() for x in (animation.get("effects") or [])[:6]],
        "camera": _name_key(animation.get("camera") or "wide") if _name_key(animation.get("camera") or "wide") in {"wide", "push_in", "close", "pan_left", "pan_right", "shake"} else "wide",
        "dialogue": str(scene.get("dialogue") or "")[:180],
        "action_text": str(scene.get("action") or "")[:240],
        "duration_seconds": max(0.5, min(15.0, duration)),
    }


def _gradient(draw, width, height, top, bottom):
    for y in range(height):
        t = y / max(1, height - 1)
        color = tuple(int(top[i] * (1 - t) + bottom[i] * t) for i in range(3))
        draw.line((0, y, width, y), fill=color)


@lru_cache(maxsize=16)
def _background(width, height, kind):
    image = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(image)
    palettes = {
        "castle": ((18, 17, 29), (49, 29, 35)),
        "cathedral": ((36, 35, 48), (111, 91, 65)),
        "dungeon": ((9, 12, 21), (35, 31, 42)),
        "treasury": ((32, 23, 22), (92, 59, 29)),
        "battlefield": ((16, 19, 30), (68, 37, 42)),
        "crypt": ((10, 16, 20), (31, 38, 43)),
        "village": ((25, 28, 34), (83, 65, 49)),
        "forge": ((13, 13, 18), (78, 39, 26)),
        "war_factory": ((10, 15, 21), (48, 53, 58)),
        "siege_engine": ((17, 17, 21), (67, 43, 32)),
    }
    _gradient(draw, width, height, *palettes[kind])
    # Layered arches and towers give each scene a readable, repeatable setting.
    accent = (178, 139, 73) if kind == "cathedral" else (79, 71, 91)
    shadow = (12, 13, 21)
    horizon = int(height * 0.78)
    for x in range(-width // 2, width * 2, int(width * 0.48)):
        draw.rectangle((x, int(height * 0.15), x + int(width * .12), horizon), fill=shadow)
        draw.pieslice((x - int(width * .06), int(height * .04), x + int(width * .18), int(height * .38)),
                      180, 360, fill=accent if kind == "cathedral" else shadow)
        draw.rectangle((x + int(width * .01), int(height * .20), x + int(width * .11), horizon), fill=shadow)
        if kind in {"cathedral", "treasury"}:
            draw.line((x + int(width * .06), int(height * .23), x + int(width * .06), horizon),
                      fill=(112, 87, 57), width=max(2, width // 220))
    if kind in {"castle", "crypt", "dungeon"}:
        for x in (int(width * .12), int(width * .82)):
            draw.polygon([(x, horizon), (x, int(height * .25)), (x + width * .07, int(height * .12)),
                          (x + width * .14, int(height * .25)), (x + width * .14, horizon)], fill=(8, 10, 17))
    if kind in {"forge", "war_factory", "siege_engine"}:
        # Industrial-fantasy silhouettes: flywheels, pistons, gantries and chains.
        steel, rust = (83, 91, 99), (119, 62, 43)
        for gx, gy, gr in ((width*.16, height*.43, width*.105), (width*.83, height*.36, width*.13)):
            draw.ellipse((gx-gr, gy-gr, gx+gr, gy+gr), outline=steel, width=max(5, width//55))
            draw.ellipse((gx-gr*.28, gy-gr*.28, gx+gr*.28, gy+gr*.28), outline=rust, width=max(4, width//70))
            for tooth in range(12):
                angle = tooth*math.tau/12
                draw.line((gx+math.cos(angle)*gr*.78, gy+math.sin(angle)*gr*.78, gx+math.cos(angle)*gr*1.13, gy+math.sin(angle)*gr*1.13), fill=steel, width=max(5,width//45))
        for px in (width*.28, width*.72):
            draw.rectangle((px-width*.025,height*.12,px+width*.025,height*.76), fill=(31,35,42), outline=steel, width=max(3,width//180))
            draw.rectangle((px-width*.07,height*.20,px+width*.07,height*.26), fill=rust, outline=steel, width=max(3,width//180))
            draw.line((px,height*.26,px,height*.63), fill=(145,151,153), width=max(5,width//65))
        for chain_x in (width*.40, width*.60):
            for link in range(9):
                yy=height*(.10+link*.055)
                draw.ellipse((chain_x-width*.012,yy,chain_x+width*.012,yy+height*.035), outline=(119,125,128), width=max(2,width//240))
        draw.rectangle((0,height*.72,width,height*.79), fill=(24,27,31), outline=steel, width=max(3,width//180))
    if kind == "cathedral":
        draw.polygon([(width * .36, horizon), (width * .36, height * .25), (width * .5, height * .05),
                      (width * .64, height * .25), (width * .64, horizon)], fill=(128, 104, 71))
        draw.ellipse((width * .445, height * .20, width * .555, height * .34), outline=(235, 205, 132),
                     width=max(3, width // 90))
    if kind == "treasury":
        for i in range(7):
            x = int(width * (.08 + i * .13))
            y = int(height * (.70 + .025 * math.sin(i)))
            draw.ellipse((x, y, x + width * .12, y + height * .035), fill=(183, 135, 44), outline=(255, 218, 102), width=2)
    if kind == "battlefield":
        for i in range(16):
            x = int((i * 97) % (width + 80)) - 40
            y = int(height * (.20 + (i % 5) * .08))
            draw.line((x, y, x + width * .035, y - height * .04), fill=(102, 75, 83), width=max(2, width // 300))
    draw.rectangle((0, horizon, width, height), fill=(20, 18, 25))
    draw.line((0, horizon, width, horizon), fill=(91, 75, 66), width=max(2, width // 180))
    return image


def _joint(draw, point, radius, fill, outline):
    x, y = point
    draw.ellipse((x-radius, y-radius, x+radius, y+radius), fill=fill, outline=outline, width=max(2, radius // 4))


def _segment(draw, start, end, fill, width, outline):
    draw.line((start, end), fill=outline, width=width + max(3, width // 4))
    draw.line((start, end), fill=fill, width=width)
    _joint(draw, start, max(4, width // 2), fill, outline)
    _joint(draw, end, max(4, width // 2), fill, outline)


def _draw_eerie_mask(draw, x, head_y, scale, *, trim, undead):
    """Seal every character face behind a distinctive, expressionless war mask."""
    s = scale
    dark = (13, 15, 20) if undead else (28, 31, 37)
    plate = (43, 45, 52) if undead else (174, 177, 174)
    edge = (119, 83, 150) if undead else trim
    points = [(x-38*s,head_y-27*s),(x-31*s,head_y-43*s),(x+31*s,head_y-43*s),
              (x+38*s,head_y-27*s),(x+32*s,head_y+19*s),(x+15*s,head_y+43*s),
              (x,head_y+51*s),(x-15*s,head_y+43*s),(x-32*s,head_y+19*s)]
    draw.polygon(points, fill=plate, outline=edge)
    draw.polygon([(x-29*s,head_y-13*s),(x-8*s,head_y-8*s),(x-8*s,head_y+1*s),(x-29*s,head_y-2*s)], fill=dark)
    draw.polygon([(x+8*s,head_y-8*s),(x+29*s,head_y-13*s),(x+29*s,head_y-2*s),(x+8*s,head_y+1*s)], fill=dark)
    draw.line((x,head_y-31*s,x,head_y+32*s), fill=edge, width=max(2,int(5*s)))
    draw.polygon([(x-12*s,head_y+15*s),(x+12*s,head_y+15*s),(x+7*s,head_y+31*s),(x-7*s,head_y+31*s)], fill=dark, outline=edge)
    for vent in range(3):
        yy=head_y+34*s+vent*5*s
        draw.line((x-9*s,yy,x+9*s,yy),fill=edge,width=max(1,int(2*s)))
    for side in (-1,1):
        bx=x+side*33*s
        draw.ellipse((bx-3*s,head_y+3*s,bx+3*s,head_y+9*s),fill=(205,181,126),outline=dark)

def _draw_character(draw, character, x, ground, scale, action, t, width, height):
    s = scale * min(width / 720, height / 1280)
    phase = t * math.tau
    walk = math.sin(phase * 1.5) if action in {"walk", "run", "attack"} else 0.0
    speed = 1.5 if action == "run" else 1.0
    bob = math.sin(phase * 2) * 5 * s
    if action == "hit":
        bob -= abs(math.sin(phase)) * 20 * s
    if action == "fall":
        bob += t * 55 * s
    x += math.sin(phase) * 10 * s if action in {"walk", "run"} else 0
    ground += bob
    kind = character["kind"]
    name = _name_key(character["name"])
    undead = kind == "undead"
    maiden = kind == "maiden"
    princess = kind == "princess"
    outline = (8, 8, 13)
    if undead:
        armor, trim, bone, accent = (35, 32, 43), (111, 73, 142), (202, 194, 174), (92, 205, 235)
    elif maiden:
        armor, trim, bone, accent = (232, 226, 207), (190, 148, 63), (242, 235, 218), (255, 226, 137)
    elif princess:
        armor, trim, bone, accent = (126, 39, 54), (229, 184, 91), (242, 221, 191), (255, 222, 135)
    else:
        armor, trim, bone, accent = (224, 224, 216), (198, 151, 54), (246, 236, 211), (255, 231, 151)

    hip = (int(x), int(ground - 180*s))
    leg_length = 112*s
    swing = walk * 28 * s * speed
    left_foot = (int(x - 37*s + swing), int(ground - max(0, 8*abs(walk))*s))
    right_foot = (int(x + 37*s - swing), int(ground - max(0, 8*abs(walk))*s))
    _segment(draw, hip, (int(x-38*s+swing*.5), int(ground-85*s)), armor, max(8,int(24*s)), outline)
    _segment(draw, (int(x-38*s+swing*.5), int(ground-85*s)), left_foot, bone if undead else armor, max(7,int(19*s)), outline)
    _segment(draw, hip, (int(x+38*s-swing*.5), int(ground-85*s)), armor, max(8,int(24*s)), outline)
    _segment(draw, (int(x+38*s-swing*.5), int(ground-85*s)), right_foot, bone if undead else armor, max(7,int(19*s)), outline)
    for foot in (left_foot, right_foot):
        draw.ellipse((foot[0]-24*s, foot[1]-7*s, foot[0]+25*s, foot[1]+12*s), fill=armor, outline=trim, width=max(2,int(4*s)))

    shoulder_y = int(ground - 320*s)
    torso_top = int(ground - 335*s)
    torso_bottom = int(ground - 170*s)
    if undead:
        draw.polygon([(x-66*s,torso_top),(x-45*s,torso_top-8*s),(x+48*s,torso_top-8*s),
                      (x+67*s,torso_top+55*s),(x+48*s,torso_bottom),(x-48*s,torso_bottom),
                      (x-68*s,torso_top+55*s)], fill=armor, outline=outline)
        for rib in range(5):
            yy = torso_top + (35 + rib*22)*s
            draw.arc((x-48*s,yy-20*s,x+48*s,yy+32*s), 5, 175, fill=bone, width=max(2,int(6*s)))
        draw.line((x,torso_top+8*s,x,torso_bottom-12*s), fill=trim, width=max(2,int(5*s)))
        draw.polygon([(x-72*s,torso_top+5*s),(x-125*s,torso_top+75*s),(x-100*s,ground-30*s),
                      (x-45*s,torso_bottom)], fill=(24,20,32), outline=outline)
        draw.polygon([(x+72*s,torso_top+5*s),(x+125*s,torso_top+75*s),(x+100*s,ground-30*s),
                      (x+45*s,torso_bottom)], fill=(24,20,32), outline=outline)
        if name == "vex":
            draw.polygon([(x-62*s,torso_top+25*s),(x-105*s,torso_top-20*s),(x-84*s,torso_top+78*s)], fill=trim, outline=outline)
            draw.polygon([(x+62*s,torso_top+25*s),(x+105*s,torso_top-20*s),(x+84*s,torso_top+78*s)], fill=trim, outline=outline)
        elif name == "morrow":
            draw.ellipse((x+35*s,torso_top+75*s,x+80*s,torso_top+120*s), outline=trim, width=max(3,int(5*s)))

    elif maiden or princess:
        robe = armor
        draw.polygon([(x-38*s,torso_top),(x+38*s,torso_top),(x+92*s,ground-5*s),
                      (x-92*s,ground-5*s)], fill=robe, outline=trim, width=max(2,int(5*s)))
        draw.line((x,torso_top+35*s,x,ground-8*s), fill=trim, width=max(2,int(4*s)))
        if maiden:
            draw.polygon([(x-45*s,torso_top+5*s),(x-90*s,ground-10*s),(x-65*s,ground-10*s)],
                         fill=(250,245,226), outline=trim)
        else:
            draw.polygon([(x-50*s,torso_top+12*s),(x-100*s,ground-30*s),(x-72*s,ground-30*s)],
                         fill=(79,20,39), outline=trim)
    else:
        draw.polygon([(x-65*s,torso_top),(x+65*s,torso_top),(x+50*s,torso_bottom),
                      (x-50*s,torso_bottom)], fill=armor, outline=outline)
        draw.polygon([(x-43*s,torso_top+15*s),(x,torso_top+3*s),(x+43*s,torso_top+15*s),
                      (x+30*s,torso_bottom-15*s),(x-30*s,torso_bottom-15*s)], fill=(184,184,176), outline=trim)
        draw.line((x,torso_top+20*s,x,torso_bottom-20*s), fill=trim, width=max(2,int(5*s)))

    # Head and faction-specific silhouette.
    head_y = int(ground - 390*s + bob*.25)
    radius = int(48*s)
    if undead:
        draw.ellipse((x-radius,head_y-radius,x+radius,head_y+radius), fill=bone, outline=outline, width=max(3,int(7*s)))
        if name == "ruin":
            draw.polygon([(x-43*s,head_y-25*s),(x-27*s,head_y-67*s),(x-5*s,head_y-43*s),
                          (x+12*s,head_y-67*s),(x+43*s,head_y-25*s)], fill=armor, outline=trim)
        elif name == "vex":
            draw.polygon([(x-36*s,head_y-35*s),(x-68*s,head_y-92*s),(x-8*s,head_y-55*s)], fill=trim, outline=outline)
            draw.polygon([(x+36*s,head_y-35*s),(x+68*s,head_y-92*s),(x+8*s,head_y-55*s)], fill=trim, outline=outline)
            draw.line((x-28*s,head_y-36*s,x+28*s,head_y-36*s),fill=(160,90,190),width=max(3,int(7*s)))
        else:
            draw.pieslice((x-radius,head_y-radius-18*s,x+radius,head_y+radius),180,360,fill=(25,22,31),outline=trim)
            draw.ellipse((x-28*s,head_y-12*s,x+28*s,head_y+18*s),outline=trim,width=max(2,int(4*s)))
        draw.ellipse((x-27*s,head_y-8*s,x-8*s,head_y+14*s), fill=(9,10,15))
        draw.ellipse((x+12*s,head_y-8*s,x+31*s,head_y+14*s), fill=(9,10,15))
        if name == "ruin":
            draw.ellipse((x-22*s,head_y-5*s,x-12*s,head_y+5*s), fill=accent)
        elif name == "vex":
            draw.ellipse((x+16*s,head_y-5*s,x+27*s,head_y+6*s), fill=(197,76,218))
        else:
            draw.ellipse((x-22*s,head_y-5*s,x-12*s,head_y+5*s), fill=(143,108,176))
            draw.ellipse((x+16*s,head_y-5*s,x+27*s,head_y+6*s), fill=(143,108,176))
        draw.line((x-15*s,head_y+27*s,x+18*s,head_y+27*s), fill=outline, width=max(2,int(5*s)))
        if action == "talk" and math.sin(phase * 5) > 0:
            draw.ellipse((x-13*s,head_y+20*s,x+15*s,head_y+42*s), fill=(12,9,15), outline=outline, width=max(1,int(2*s)))
        for tooth in range(4):
            draw.line((x-12*s+tooth*8*s,head_y+25*s,x-12*s+tooth*8*s,head_y+34*s), fill=outline, width=max(1,int(2*s)))
    elif maiden or princess:
        draw.ellipse((x-radius,head_y-radius,x+radius,head_y+radius), fill=bone, outline=outline, width=max(2,int(5*s)))
        hair = (91,52,35) if maiden else (114,40,51)
        draw.pieslice((x-radius-7*s,head_y-radius-13*s,x+radius+7*s,head_y+radius+25*s),180,360,fill=hair,outline=outline)
        draw.ellipse((x-19*s,head_y-4*s,x-8*s,head_y+8*s),fill=(42,35,32))
        draw.ellipse((x+8*s,head_y-4*s,x+19*s,head_y+8*s),fill=(42,35,32))
        draw.arc((x-14*s,head_y+5*s,x+14*s,head_y+28*s),10,170,fill=(123,59,56),width=max(2,int(3*s)))
        if action == "talk" and math.sin(phase * 5) > 0:
            draw.ellipse((x-9*s,head_y+12*s,x+9*s,head_y+32*s), fill=(92,34,42), outline=outline, width=max(1,int(2*s)))
        if maiden:
            draw.arc((x-65*s,head_y-82*s,x+65*s,head_y-4*s),180,360,fill=trim,width=max(3,int(7*s)))
            draw.ellipse((x-5*s,head_y-83*s,x+5*s,head_y-73*s),fill=accent)
        else:
            draw.polygon([(x-30*s,head_y-40*s),(x-20*s,head_y-82*s),(x-5*s,head_y-50*s),
                          (x+10*s,head_y-88*s),(x+28*s,head_y-40*s)],fill=trim,outline=outline)
    else:
        draw.ellipse((x-radius,head_y-radius,x+radius,head_y+radius), fill=armor, outline=outline, width=max(3,int(7*s)))
        draw.polygon([(x-48*s,head_y-16*s),(x-35*s,head_y-64*s),(x+35*s,head_y-64*s),
                      (x+48*s,head_y-16*s),(x+35*s,head_y+14*s),(x-35*s,head_y+14*s)],
                     fill=armor, outline=trim)
        draw.rectangle((x-29*s,head_y-5*s,x+29*s,head_y+12*s),fill=(22,23,28),outline=trim,width=max(2,int(3*s)))
        draw.line((x,head_y-57*s,x,head_y-24*s),fill=trim,width=max(2,int(5*s)))
        if name == "radiant champion":
            draw.polygon([(x-22*s,head_y-55*s),(x,head_y-112*s),(x+22*s,head_y-55*s)],fill=(246,240,224),outline=trim)
            for feather in range(3):
                draw.line((x-48*s+feather*10*s,head_y+20*s,x-75*s+feather*12*s,head_y+90*s),fill=(246,242,228),width=max(3,int(7*s)))
        elif name == "grand inquisitor":
            draw.polygon([(x-33*s,head_y-42*s),(x-24*s,head_y-105*s),(x,head_y-128*s),
                          (x+24*s,head_y-105*s),(x+33*s,head_y-42*s)],fill=trim,outline=outline)
            draw.ellipse((x-8*s,head_y-95*s,x+8*s,head_y-79*s),fill=(255,241,178))

    _draw_eerie_mask(draw, x, head_y, s, trim=trim, undead=undead)

    # Articulated arms; angles change continuously with the action cycle.
    left_angle, right_angle = -0.45, 0.55
    if action in {"attack", "run"}:
        right_angle = -1.75 + math.sin(phase*speed)*0.65
        left_angle = 0.95 + math.sin(phase*speed)*0.25
    elif action == "cast":
        right_angle = -2.65 + math.sin(phase*2)*0.12
        left_angle = -1.8
    elif action in {"victory", "point"}:
        right_angle = -2.55
        left_angle = -2.35 if action == "victory" else 0.65
    elif action == "hit":
        left_angle, right_angle = 1.45, -1.45
    arm_length = 105*s
    shoulders = [(x-59*s,shoulder_y),(x+59*s,shoulder_y)]
    hands = []
    for shoulder, angle in zip(shoulders,(left_angle,right_angle)):
        elbow=(int(shoulder[0]+math.sin(angle)*arm_length*.52),int(shoulder[1]+math.cos(angle)*arm_length*.52))
        hand=(int(shoulder[0]+math.sin(angle)*arm_length),int(shoulder[1]+math.cos(angle)*arm_length))
        _segment(draw,shoulder,elbow,armor,max(8,int(27*s)),outline)
        _segment(draw,elbow,hand,bone if undead else armor,max(7,int(21*s)),outline)
        hands.append(hand)
    # Weapons are part of the animated rig, not a static prop pasted onto a still.
    if kind in {"undead","knight"}:
        hand=hands[1]
        blade_angle=right_angle-0.35
        if name == "ruin":
            shaft_end=(int(hand[0]+math.sin(blade_angle)*165*s),int(hand[1]+math.cos(blade_angle)*165*s))
            draw.line((hand,shaft_end),fill=(19,18,22),width=max(8,int(16*s)))
            draw.line((hand,shaft_end),fill=(130,91,65),width=max(4,int(8*s)))
            hx,hy=shaft_end
            draw.polygon([(hx-48*s,hy-29*s),(hx+42*s,hy-29*s),(hx+56*s,hy-8*s),(hx+42*s,hy+29*s),(hx-48*s,hy+29*s),(hx-62*s,hy)],fill=(38,39,45),outline=(142,105,77))
            draw.line((hx-43*s,hy-17*s,hx+38*s,hy-17*s),fill=(114,120,126),width=max(2,int(4*s)))
            draw.ellipse((hx-7*s,hy-7*s,hx+7*s,hy+7*s),fill=(114,78,155))
        else:
            length=205*s; blade_width=29*s
            tip=(hand[0]+math.sin(blade_angle)*length,hand[1]+math.cos(blade_angle)*length)
            perp=(math.cos(blade_angle)*blade_width,-math.sin(blade_angle)*blade_width)
            base=(hand[0]+math.sin(blade_angle)*24*s,hand[1]+math.cos(blade_angle)*24*s)
            polygon=[(base[0]-perp[0],base[1]-perp[1]),tip,(base[0]+perp[0],base[1]+perp[1])]
            draw.polygon(polygon,fill=(58,63,70),outline=(12,13,17))
            draw.line((base[0],base[1],tip[0],tip[1]),fill=(205,207,202),width=max(2,int(4*s)))
            guard=(int(hand[0]-math.cos(blade_angle)*31*s),int(hand[1]+math.sin(blade_angle)*31*s))
            draw.line((guard[0]-35*s,guard[1]-35*s,guard[0]+35*s,guard[1]+35*s),fill=trim,width=max(4,int(11*s)))
            draw.ellipse((hand[0]-9*s,hand[1]-9*s,hand[0]+9*s,hand[1]+9*s),fill=trim,outline=outline)
    elif maiden:
        hand=hands[1]
        staff=(hand[0]+int(10*s),hand[1]-int(190*s))
        draw.line((hand,staff),fill=(107,72,39),width=max(4,int(9*s)))
        draw.ellipse((staff[0]-15*s,staff[1]-15*s,staff[0]+15*s,staff[1]+15*s),fill=accent,outline=trim,width=max(2,int(4*s)))
    return hands


def render_frame(scene, t, *, width=720, height=1280):
    """Render one fully animated frame; exposed for deterministic QA."""
    if isinstance(scene, dict) and "animation" not in scene and all(
        key in scene for key in ("background", "characters", "effects", "action_text", "duration_seconds")
    ):
        spec = scene
    else:
        spec = normalize_scene(scene)
    image = _background(width, height, spec["background"]).copy()
    draw = ImageDraw.Draw(image)
    positions = {"left": width*.32, "center": width*.50, "right": width*.68}
    undead_positions = [positions[ch["position"]] for ch in spec["characters"] if ch["kind"] == "undead"]
    holy_positions = [positions[ch["position"]] for ch in spec["characters"] if ch["kind"] != "undead"]
    undead_x = undead_positions[0] if undead_positions else width*.32
    holy_x = holy_positions[0] if holy_positions else width*.68
    for index, character in enumerate(spec["characters"]):
        x = positions[character["position"]]
        if len(spec["characters"]) > 1 and character["position"] == "center":
            x += (index - (len(spec["characters"])-1)/2) * width*.16
        _draw_character(draw, character, x, height*.83, character["scale"],
                        character["action"], t, width, height)
    # Faction-coded magic effects animate independently over the characters.
    effects = " ".join(spec["effects"] + [spec["action_text"].lower()])
    if any(word in effects for word in ("holy", "radiant", "divine", "judgement", "smite")):
        color=(255,224,143)
        radius=int(width*(.12+.025*math.sin(t*8)))
        draw.arc((holy_x-radius,height*.42-radius,holy_x+radius,height*.42+radius),
                 int(t*180)%360,int(t*180)%360+245,fill=color,width=max(3,width//100))
        for i in range(5):
            px=holy_x+math.cos(t*5+i*1.25)*radius
            py=height*.43+math.sin(t*5+i*1.25)*radius
            draw.ellipse((px-4,py-4,px+4,py+4),fill=color)
    if any(word in effects for word in ("necrom", "soul", "grave", "decay", "violet", "curse")):
        color=(137,83,190)
        radius=int(width*(.13+.035*math.sin(t*6)))
        cx,cy=undead_x,height*.45
        draw.ellipse((cx-radius,cy-radius,cx+radius,cy+radius),outline=color,width=max(3,width//90))
        for i in range(7):
            angle=t*3+i*math.tau/7
            px=cx+math.cos(angle)*radius
            py=cy+math.sin(angle)*radius
            draw.polygon([(px,py-9),(px+6,py+7),(px-6,py+7)],fill=(92,205,235))
    # Simple camera language gives the editor meaningful shot changes.
    camera = spec["camera"]
    if camera in {"push_in", "close"}:
        zoom = 1.0 + (0.06 * t if camera == "push_in" else 0.10)
        crop_w, crop_h = int(width / zoom), int(height / zoom)
        left, top = (width - crop_w) // 2, (height - crop_h) // 2
        image = image.crop((left, top, left + crop_w, top + crop_h)).resize((width, height), Image.Resampling.LANCZOS)
        draw = ImageDraw.Draw(image)
    elif camera in {"pan_left", "pan_right"}:
        shift = int(math.sin(t * math.pi) * width * 0.035)
        if camera == "pan_left":
            shift = -shift
        image = image.transform((width, height), Image.Transform.AFFINE, (1, 0, shift, 0, 1, 0), resample=Image.Resampling.BICUBIC)
        draw = ImageDraw.Draw(image)
    elif camera == "shake":
        shift_x = int(math.sin(t * 55) * width * 0.009)
        shift_y = int(math.cos(t * 43) * height * 0.004)
        image = image.transform((width, height), Image.Transform.AFFINE, (1, 0, shift_x, 0, 1, shift_y), resample=Image.Resampling.BICUBIC)
        draw = ImageDraw.Draw(image)

    if spec["dialogue"]:
        try:
            font=ImageFont.truetype("DejaVuSans-Bold.ttf", size=max(18, int(width*.034)))
        except OSError:
            font=ImageFont.load_default()
        text=spec["dialogue"]
        # A restrained speech panel; the main narration remains in timed subtitles.
        box=(width*.07,height*.09,width*.93,height*.18)
        draw.rounded_rectangle(box,radius=16,fill=(12,12,18),outline=(207,174,103),width=3)
        words=text.split()
        lines=[]; line=""
        for word in words:
            candidate=(line+" "+word).strip()
            if draw.textbbox((0,0),candidate,font=font)[2] > width*.80 and line:
                lines.append(line); line=word
            else: line=candidate
        if line: lines.append(line)
        for i,line in enumerate(lines[:2]):
            draw.text((width*.10,height*.105+i*(max(18,int(width*.034))+6)),line,font=font,fill=(245,239,223))
    return image


class Rigged2DRenderer:
    """Render reusable articulated 2D puppets and action scenes to an MP4."""

    def __init__(self, ffmpeg="ffmpeg", *, width=720, height=1280, fps=24, max_scenes=12):
        self.ffmpeg=ffmpeg
        self.width=int(width); self.height=int(height); self.fps=int(fps); self.max_scenes=int(max_scenes)
        if self.width < 320 or self.height < 568 or self.width % 2 or self.height % 2 or not 6 <= self.fps <= 30:
            raise ValueError("2D render dimensions must be even and at least 320x568; fps must be 6-30")

    def render(self, *, scenes, audio, output, target_seconds=55, subtitle_path=None, _encoder_override=None):
        if not scenes or not isinstance(scenes,(list,tuple)) or len(scenes)>self.max_scenes:
            raise ValueError(f"Animation must contain 1-{self.max_scenes} scenes")
        normalized=[normalize_scene(scene) for scene in scenes]
        target=float(target_seconds)
        if not math.isfinite(target) or not 5 <= target <= 60:
            raise ValueError("Animated short duration must be between 5 and 60 seconds")
        audio=Path(audio); output=Path(output)
        if not audio.is_file():
            raise ValueError("Animation audio file does not exist")
        if subtitle_path is not None and not Path(subtitle_path).is_file():
            raise ValueError("Animation subtitle file does not exist")
        output.parent.mkdir(parents=True,exist_ok=True)
        total_frames=int(round(target*self.fps))
        weights=[scene["duration_seconds"] for scene in normalized]
        total_weight=sum(weights)
        frame_counts=[max(1,int(total_frames*w/total_weight)) for w in weights]
        while sum(frame_counts)>total_frames:
            idx=max(range(len(frame_counts)),key=frame_counts.__getitem__)
            if frame_counts[idx]<=1: break
            frame_counts[idx]-=1
        while sum(frame_counts)<total_frames:
            idx=max(range(len(frame_counts)),key=weights.__getitem__)
            frame_counts[idx]+=1
        temporary=output.with_name(output.stem+".partial"+output.suffix)
        requested_encoder = (_encoder_override or os.getenv("ACE_ANIMATION_VIDEO_CODEC", "libx264")).strip().lower()
        if requested_encoder not in {"libx264", "h264_nvenc"}:
            raise ValueError("ACE_ANIMATION_VIDEO_CODEC must be libx264 or h264_nvenc")
        encoder = requested_encoder
        if encoder == "h264_nvenc":
            probe = subprocess.run(
                [self.ffmpeg, "-hide_banner", "-encoders"],
                capture_output=True, text=True,
            )
            if probe.returncode != 0 or "h264_nvenc" not in probe.stdout:
                # The worker remains functional on free CPU-only hosts; when
                # NVENC is available, CUDA_VISIBLE_DEVICES isolates GPU 1.
                encoder = "libx264"
        command=[self.ffmpeg,"-y","-f","rawvideo","-vcodec","rawvideo","-pix_fmt","rgb24",
                 "-s",f"{self.width}x{self.height}","-r",str(self.fps),"-i","-",
                 "-i",str(audio),"-map","0:v:0","-map","1:a:0","-shortest"]
        if encoder == "h264_nvenc":
            command += ["-c:v", "h264_nvenc", "-preset", "p4", "-cq", "23"]
        else:
            command += ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "23"]
        command += ["-pix_fmt","yuv420p","-c:a","aac","-b:a","160k","-movflags","+faststart"]
        if subtitle_path is not None:
            sub=str(Path(subtitle_path).resolve()).replace("\\","\\\\").replace(":","\\:").replace("'","\\'")
            command += ["-vf",f"subtitles=filename='{sub}':force_style='FontName=DejaVu Sans,FontSize=18,Outline=2,Shadow=1,MarginV=110,Alignment=2'"]
        command += [str(temporary)]
        try:
            with tempfile.TemporaryFile() as error_log:
                process=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=error_log)
                try:
                    for scene, count in zip(normalized,frame_counts):
                        for frame_index in range(count):
                            local_t=frame_index/max(1,count-1)
                            frame=render_frame(scene,local_t,width=self.width,height=self.height)
                            # Short fade at scene boundaries prevents abrupt visual pops.
                            fade=min(1.0,frame_index/max(1,int(self.fps*.18)),(count-1-frame_index)/max(1,int(self.fps*.18)))
                            if fade < 1:
                                frame=Image.blend(Image.new("RGB",frame.size,(0,0,0)),frame,_clamp(fade))
                            process.stdin.write(frame.tobytes())
                    process.stdin.close()
                    return_code=process.wait(timeout=max(120,target*8))
                except Exception:
                    process.kill(); process.wait()
                    raise
                if return_code != 0:
                    error_log.seek(0)
                    detail=error_log.read()[-5000:].decode("utf-8","replace")
                    if encoder == "h264_nvenc":
                        # A visible encoder does not guarantee a working driver
                        # or device. Retry once with the free CPU encoder.
                        temporary.unlink(missing_ok=True)
                        return self.render(
                            scenes=scenes, audio=audio, output=output,
                            target_seconds=target_seconds, subtitle_path=subtitle_path,
                            _encoder_override="libx264",
                        )
                    raise RuntimeError("2D animation encoding failed: "+detail)
            if not temporary.is_file() or temporary.stat().st_size < 1024:
                raise RuntimeError("2D animation renderer produced an empty video")
            temporary.replace(output)
        finally:
            if temporary.exists():
                temporary.unlink()
        return output
