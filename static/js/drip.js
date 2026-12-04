(function () {
    "use strict";

    // Paint day: start_delay seconds after the page loads, a big drop of paint falls
    // onto the logo and splashes. The logo turns into wet paint and melts, drips run
    // from it down the page, and where they reach the line under the header the paint
    // runs along it with drips falling from it. More drops follow, and their paint runs
    // down over the logo. New paint always lands on top of older paint. Active while
    // drip.from <= now < drip.until (UTC, the visitor's clock), default eye logo only.
    //
    // Everything sits in #drip-layer, which covers the page and scrolls with it:
    // - a trails canvas (top PAGE_SCREENS screen heights) that only ever gets the newest
    //   piece of each moving drip added: never cleared, no paint history kept;
    // - one element per moving drip for its head;
    // - a small canvas for the logo, under the paint, redrawn while it melts.
    // If the logo or the header line moves (a phone turned, a window resized), the paint
    // no longer lines up, so it is wiped and a new drop falls.
    // The frame loop runs only while something moves; in between, one timeout waits.
    //
    // On touch screens the drips run along gravity from the tilt sensor. iOS asks for
    // permission on the first tap.
    //
    // ?drip=1 runs it regardless of the dates and of Reduce Motion; ?drip=off turns it
    // off for that load.

    var cfg = (window.SITE_CONFIG || {}).drip;
    if (!cfg || !cfg.enabled) return;

    var logo = document.getElementById("logo");
    if (!logo || logo.getAttribute("data-logo") !== "default") return;

    var arg = null;
    try {
        arg = new URLSearchParams(window.location.search).get("drip");
    } catch (e) {
        arg = null;
    }
    if (arg === "off") return;
    var forced = arg !== null;
    if (!forced && window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;

    var from = cfg.from ? Date.parse(cfg.from) : -Infinity;
    var until = cfg.until ? Date.parse(cfg.until) : Infinity;
    if (isNaN(from) || isNaN(until)) return;

    var openingDrips = Math.max(0, Number(cfg.opening_drips) || 0);
    var perMinute = Math.max(0, Number(cfg.drips_per_minute) || 0);
    var frameStep = 1 / Math.max(1, Number(cfg.updates_per_second) || 30);
    var startDelay = Math.max(0, Number(cfg.start_delay) || 0);
    var dropsPerMinute = Math.max(0, Number(cfg.drops_per_minute) || 0);

    var HOUR = 3600000;
    var PAGE_SCREENS = 2.5;      // trails canvas height in screen heights
    var MAX_PIXELS = 4500000;    // trails canvas backing store cap, about 18 MB
    // Paint is stored at about one pixel per px and scaled up by the browser, which
    // softens its edges (the haze) and keeps the canvases small
    var SOFT = Math.min(1, 0.7 * (window.devicePixelRatio || 1));
    var MAX_ACTIVE = 14;
    var OPENING_S = 60;          // opening pour, before the steady trickle
    var MELT_S = 75;             // the logo slumps over this long
    var FALL_S = 0.45;           // the first drop's fall onto the logo
    var LEDGE_SPEED = 35;        // px/s along the header line
    var LX = -0.6;               // light from the upper left
    var LY = -0.8;
    var HEAD = 20;               // head element size before scaling
    var RAD = Math.PI / 180;
    var TWO_PI = 2 * Math.PI;

    // Default eye logo (chuntfm_eye.svg) in its own viewBox units
    var VIEW_X = 103.728;
    var VIEW_Y = 144.043;
    var VIEW_W = 737.583;
    var TOP = 145.561;
    var BOTTOM = 724.501;
    var MID_X = 472.17;
    var MAX_SAG = 70;            // slump of the lowest parts, viewBox units
    var SPREAD = 14;             // the paint spreads this far to every side
    var WOBBLE = 7;              // and unevenly, by up to this much
    var LOGO_D = "M 472.17 145.561 C 315.54 145.561 178.79 261.991 105.63 435.031 C 127.32 486.321 154.59 532.631 186.3 572.411 L 186.3 435.031 C 221.98 435.031 250.91 463.961 250.91 499.641 L 250.91 639.141 C 259.75 646.571 268.81 653.571 278.06 660.111 L 278.06 435.031 C 313.74 435.031 342.67 463.961 342.67 499.641 L 342.67 696.871 C 351.9 700.931 361.28 704.571 370.77 707.761 L 370.77 549.881 C 406.45 549.881 435.38 578.811 435.38 614.491 L 435.38 722.341 C 447.5 723.771 459.77 724.501 472.17 724.501 C 628.8 724.501 765.55 608.071 838.71 435.031 C 765.55 261.991 628.8 145.561 472.17 145.561 Z M 645.72 558.191 C 577.7 558.191 522.56 503.051 522.56 435.031 C 522.56 367.011 577.7 311.871 645.72 311.871 C 713.74 311.871 768.88 367.011 768.88 435.031 C 768.88 503.051 713.73 558.191 645.72 558.191 Z";

    var playerRow = document.getElementById("player-row");
    var layer = null;
    var trails = null;
    var tctx = null;
    var tdpr = 1;                // trails canvas pixels per px
    var melt = null;
    var mctx = null;
    var pal = null;
    var W = 0;
    var H = 0;
    var outline = [];
    var tongues = [];
    var maxReach = 0;            // lowest a tongue tip gets, viewBox units below the logo
    var logoX = 0;
    var logoY = 0;
    var logoW = 0;
    var logoH = 0;
    var sc = 1;                  // px per viewBox unit
    var size = 1;                // logo size relative to the desktop 70 px
    var pad = 8;                 // room around the logo on its canvas
    var lineY = 0;
    var ledgeW = 5;
    var ledgeMin = 0;
    var ledgeMax = 0;
    var ledges = false;
    var meltDone = false;
    var started = false;
    var drips = [];
    var spawning = false;
    var elapsed = 0;             // seconds of drawing since the start
    var landed = -1;             // elapsed when the drop hit the logo; -1 while it falls
    var fall = null;             // the falling drop
    var nextDrop = Infinity;     // elapsed when the next drop falls
    var resizeTimer = null;
    var nextDue = 0;
    var raf = 0;
    var lastTs = 0;
    var acc = 0;
    var sleepTimer = null;
    var asking = false;
    var gx = 0;                  // gravity on the screen: length 1 upright, 0 lying flat
    var gy = 1;

    function rand(a, b) {
        return a + Math.random() * (b - a);
    }

    function clamp(v, a, b) {
        return Math.max(a, Math.min(b, v));
    }

    // --- Colors ---

    function rgb(hex) {
        hex = hex.trim().replace("#", "");
        if (hex.length === 3) hex = hex[0] + hex[0] + hex[1] + hex[1] + hex[2] + hex[2];
        var n = parseInt(hex, 16);
        return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
    }

    // Paint tones from the CSS variables on #drip-layer (they follow the theme)
    function readPal() {
        var cs = window.getComputedStyle(layer);
        var p = {};
        ["body", "mid", "light"].forEach(function (k) {
            var c = rgb(cs.getPropertyValue("--drip-" + k) || "#000");
            p[k] = "rgb(" + c.join(",") + ")";
            p[k + "L"] = c[0];
        });
        return p;
    }

    // Turn existing paint from one palette into another, tone by tone
    function remap(a, b) {
        var xs = [a.bodyL, a.midL, a.lightL];
        var ys = [b.bodyL, b.midL, b.lightL];
        var lut = new Uint8ClampedArray(256);
        for (var v = 0; v < 256; v++) {
            var i = v <= xs[1] ? 0 : 1;
            var span = xs[i + 1] - xs[i] || 1;
            lut[v] = ys[i] + (ys[i + 1] - ys[i]) * (v - xs[i]) / span;
        }
        var img = tctx.getImageData(0, 0, trails.width, trails.height);
        var px = img.data;
        for (var j = 0; j < px.length; j += 4) {
            if (px[j + 3]) px[j] = px[j + 1] = px[j + 2] = lut[px[j]];
        }
        tctx.putImageData(img, 0, 0);
    }

    function recolor() {
        var p = readPal();
        if (p.body === pal.body) return;
        remap(pal, p);
        pal = p;
        drawLogo();
    }

    function watchTheme() {
        if (window.MutationObserver) {
            new MutationObserver(recolor).observe(document.documentElement, {
                attributes: true,
                attributeFilter: ["data-theme"]
            });
        }
        var mq = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)");
        if (!mq) return;
        if (mq.addEventListener) {
            mq.addEventListener("change", recolor);
        } else if (mq.addListener) {
            mq.addListener(recolor);
        }
    }

    // A matte drop of paint, rx across and ry along its direction (ux, uy)
    function drop(c, x, y, rx, ry, ux, uy) {
        var r = Math.max(rx, ry);
        var g = c.createRadialGradient(x - r * 0.25, y - r * 0.3, 0, x, y, r);
        g.addColorStop(0, pal.light);
        g.addColorStop(0.4, pal.mid);
        g.addColorStop(0.85, pal.body);
        c.fillStyle = g;
        c.beginPath();
        c.ellipse(x, y, rx, ry, Math.atan2(-ux, uy), 0, TWO_PI);
        c.fill();
    }

    // A hanging drop: a neck n wide each side at (x, y0) swelling into a bulb of radius r that ends at yb
    function pear(c, x, y0, n, r, yb) {
        var cy = yb - r;
        var my = y0 + (cy - y0) * 0.5;
        c.moveTo(x - n, y0);
        c.bezierCurveTo(x - n, my, x - r, cy - r * 0.6, x - r, cy);
        c.arc(x, cy, r, Math.PI, 0, true);
        c.bezierCurveTo(x + r, cy - r * 0.6, x + n, my, x + n, y0);
        c.closePath();
    }

    // --- The logo ---

    // Outline subpaths of the eye as points every `step` units
    function sample(d, step) {
        var t = d.match(/[MLCZ]|-?[\d.]+/g);
        var subs = [];
        var pts = null;
        var i = 0;
        var cx = 0;
        var cy = 0;
        function num() { return parseFloat(t[i++]); }
        function dist(ax, ay, bx, by) { return Math.sqrt((bx - ax) * (bx - ax) + (by - ay) * (by - ay)); }
        while (i < t.length) {
            var c = t[i++];
            var n, k, x, y;
            if (c === "M") {
                cx = num();
                cy = num();
                pts = [{ x: cx, y: cy }];
                subs.push(pts);
            } else if (c === "L") {
                x = num();
                y = num();
                n = Math.max(1, Math.ceil(dist(cx, cy, x, y) / step));
                for (k = 1; k <= n; k++) pts.push({ x: cx + (x - cx) * k / n, y: cy + (y - cy) * k / n });
                cx = x;
                cy = y;
            } else if (c === "C") {
                var x1 = num(), y1 = num(), x2 = num(), y2 = num();
                x = num();
                y = num();
                n = Math.max(1, Math.ceil((dist(cx, cy, x1, y1) + dist(x1, y1, x2, y2) + dist(x2, y2, x, y)) / step));
                for (k = 1; k <= n; k++) {
                    var s = k / n, r = 1 - s;
                    pts.push({
                        x: r * r * r * cx + 3 * r * r * s * x1 + 3 * r * s * s * x2 + s * s * s * x,
                        y: r * r * r * cy + 3 * r * r * s * y1 + 3 * r * s * s * y2 + s * s * s * y
                    });
                }
                cx = x;
                cy = y;
            }
        }
        return subs;
    }

    // Points of the outline, with what moves them: slump (by height and a wavy
    // unevenness along x), an uneven edge across the outline and, on the bottom
    // edge, the tongue of paint they belong to
    function buildLogo() {
        outline = sample(LOGO_D, 2.5);
        var ph = [rand(0, 6), rand(0, 6), rand(0, 6)];
        function noise(x) {
            return 0.5 * Math.sin(0.021 * x + ph[0]) + 0.3 * Math.sin(0.047 * x + ph[1]) + 0.2 * Math.sin(0.093 * x + ph[2]);
        }

        // Lowest outline point near x, to find the bottom edge
        var outer = outline[0];
        function low(x, tol) {
            var y = -Infinity;
            for (var i = 0; i < outer.length; i++) {
                if (Math.abs(outer[i].x - x) <= tol && outer[i].y > y) y = outer[i].y;
            }
            return y;
        }

        // Tongues: the two fingers between the cut-outs, the tip of the left part,
        // then a few along the bottom of the eye
        var spots = [[264.5, 13.5, 1], [356.7, 14, 1], [174, 11, 2]];
        for (var tries = 0; spots.length < 7 && tries < 200; tries++) {
            var c = rand(475, 750);
            var s = rand(26, 44);
            var free = true;
            for (var j = 0; j < spots.length; j++) {
                if (Math.abs(c - spots[j][0]) < spots[j][1] + s + 25) free = false;
            }
            if (free) spots.push([c, s, 3]);
        }
        tongues = spots.map(function (sp) {
            var y0 = low(sp[0], 2);
            var kind = sp[2];
            var t = {
                c: sp[0],
                s: sp[1],
                y0: y0,
                u: (y0 - TOP) / (BOTTOM - TOP),
                n: noise(sp[0]),
                amax: kind === 1 ? rand(200, 320) : kind === 2 ? rand(120, 200) : rand(60, 240),
                t0: kind === 1 ? rand(0.5, 3) : kind === 2 ? rand(3, 10) : rand(5, 40),
                dur: kind === 1 ? rand(8, 16) : rand(12, 35),
                a: 0,
                released: false
            };
            return t;
        });
        maxReach = 0;
        tongues.forEach(function (t) {
            maxReach = Math.max(maxReach, t.y0 - BOTTOM + MAX_SAG * 1.5 + t.amax + t.s * 3);
        });

        outline.forEach(function (sub, si) {
            var along = 1000 * si;
            sub.forEach(function (p, i) {
                var a = sub[(i - 3 + sub.length) % sub.length];
                var b = sub[(i + 3) % sub.length];
                var tl = Math.sqrt((b.x - a.x) * (b.x - a.x) + (b.y - a.y) * (b.y - a.y)) || 1;
                p.nx = (b.y - a.y) / tl;
                p.ny = (a.x - b.x) / tl;
                if (i > 0) along += Math.sqrt((p.x - sub[i - 1].x) * (p.x - sub[i - 1].x) + (p.y - sub[i - 1].y) * (p.y - sub[i - 1].y));
                p.w = noise(along);
                p.u = (p.y - TOP) / (BOTTOM - TOP);
                p.n = noise(p.x);
                p.k = -1;
                if (si !== 0 || p.y < low(p.x, 1.3) - 1.5) return;
                for (var k = 0; k < tongues.length; k++) {
                    var dx = (p.x - tongues[k].c) / tongues[k].s;
                    if (dx > -1 && dx < 1) {
                        p.k = k;
                        p.g = Math.sqrt(1 - dx * dx);
                    }
                }
            });
        });
    }

    // Seconds since the drop landed
    function meltT() {
        return landed < 0 ? 0 : elapsed - landed;
    }

    function meltP() {
        var x = Math.min(1, meltT() / MELT_S);
        return 1 - (1 - x) * (1 - x);
    }

    // How far the paint has spread: quickly as the drop lands, then slowly as it melts
    function spreadP() {
        return landed < 0 ? 0 : 0.5 * (1 - Math.exp(-meltT() / 0.3)) + 0.5 * meltP();
    }

    // Where a point of the logo has slumped to, in viewBox units: the lower parts sink most
    function slump(x, y, u, n, P) {
        return {
            x: x + P * 0.04 * (x - MID_X) * u,
            y: y + P * MAX_SAG * (0.15 + 0.85 * Math.pow(u, 1.6)) * (1 + 0.5 * n)
        };
    }

    // Tongue tip in logo-canvas px
    function tipLocal(t, P) {
        var m = slump(t.c, t.y0, t.u, t.n, P);
        return { x: (m.x - VIEW_X) * sc + pad, y: (m.y + t.a - VIEW_Y) * sc + pad };
    }

    function drawLogo() {
        if (!mctx) return;
        var P = meltP();
        var S = spreadP();
        var E = S * WOBBLE;
        var path = new Path2D();
        outline.forEach(function (sub) {
            for (var i = 0; i < sub.length; i++) {
                var p = sub[i];
                var m = slump(p.x, p.y, p.u, p.n, P);
                var x = (m.x + E * p.w * p.nx - VIEW_X) * sc + pad;
                var y = (m.y + E * p.w * p.ny + (p.k >= 0 ? tongues[p.k].a * p.g : 0) - VIEW_Y) * sc + pad;
                if (i === 0) {
                    path.moveTo(x, y);
                } else {
                    path.lineTo(x, y);
                }
            }
            path.closePath();
        });

        var d = SOFT;
        mctx.setTransform(d, 0, 0, d, 0, 0);
        mctx.clearRect(0, 0, melt.width, melt.height);
        // A drop swelling at the end of each tongue until it runs on down the page
        var drops = new Path2D();
        tongues.forEach(function (t) {
            if (t.released || t.a < t.s * 1.5) return;
            var tip = tipLocal(t, P);
            var f = t.a / t.amax;
            var r = t.s * sc * (1 + 0.7 * f);
            pear(drops, tip.x, tip.y - r * 3.2, r * (0.75 - 0.3 * f), r, tip.y + r * 0.3);
        });

        // The shape filled, then widened on every side by an outline as wide as the spread
        mctx.fillStyle = pal.body;
        mctx.strokeStyle = pal.body;
        mctx.lineJoin = "round";
        mctx.lineWidth = 2 * S * SPREAD * sc;
        mctx.fill(path, "evenodd");
        mctx.fill(drops);
        if (S > 0) {
            mctx.stroke(path);
            mctx.stroke(drops);
        }
    }

    // Where the logo is on the page, and the logo canvas sized to cover it as it melts
    function measure() {
        var b = document.body.getBoundingClientRect();
        var r = logo.getBoundingClientRect();
        logoX = r.left - b.left;
        logoY = r.top - b.top;
        logoW = r.width;
        logoH = r.height;
        sc = logoW / VIEW_W;
        size = clamp(logoW / 70, 0.6, 1.2);
        ledgeW = 11 * size;
        lineY = (playerRow ? playerRow.getBoundingClientRect().top : r.bottom) - b.top - 1;

        var mw = logoW + 2 * pad;
        var mh = logoH + 2 * pad + maxReach * sc;
        var d = SOFT;
        melt.style.left = (logoX - pad) + "px";
        melt.style.top = (logoY - pad) + "px";
        melt.style.width = mw + "px";
        melt.style.height = mh + "px";
        melt.width = Math.round(mw * d);
        melt.height = Math.round(mh * d);
    }

    // Advance the melt; a tongue at full length starts a drip down the page
    function meltStep() {
        var mt = meltT();
        tongues.forEach(function (t) {
            var x = clamp((mt - t.t0) / t.dur, 0, 1);
            t.a = t.amax * x * x * (3 - 2 * x);
            if (x >= 1 && !t.released) {
                t.released = true;
                tongueDrip(t);
            }
        });
        drawLogo();
        var end = MELT_S;
        tongues.forEach(function (t) { end = Math.max(end, t.t0 + t.dur); });
        if (mt >= end) meltDone = true;
    }

    // --- The drop ---

    // A drop of paint falls from above the page onto the logo. The first one is big
    // and turns the logo into paint; later ones are smaller and land anywhere on it.
    function dropIn(first) {
        if (fall) layer.removeChild(fall.el);
        if (first) {
            landed = -1;
            meltDone = false;
            nextDrop = Infinity;
            logo.style.opacity = "";
            melt.style.visibility = "hidden";
        }
        var el = document.createElement("i");
        el.className = "drip-head drip-fall";
        layer.appendChild(el);
        fall = first
            ? { el: el, first: true, t0: elapsed, x: logoX + logoW * 0.5, y: logoY + logoH * 0.45, w: logoW * 0.42 }
            : { el: el, first: false, t0: elapsed, x: logoX + logoW * rand(0.25, 0.75), y: logoY + logoH * rand(0.2, 0.45), w: logoW * rand(0.2, 0.3) };
        fallStep();
    }

    function dropDue() {
        if (spawning && !fall && landed >= 0 && elapsed >= nextDrop) dropIn(false);
    }

    // Falling faster and longer; on landing the logo turns into paint and paint splashes
    function fallStep() {
        var k = Math.min(1, (elapsed - fall.t0) / FALL_S);
        var wx = fall.w * (1 - 0.15 * k);
        var wy = fall.w * (1.25 + 0.35 * k);
        var y = -wy + (fall.y + wy) * k * k;
        fall.el.style.transform = "translate(" + fall.x.toFixed(1) + "px," + y.toFixed(1) + "px) scale(" +
            (wx / HEAD).toFixed(3) + "," + (wy / HEAD).toFixed(3) + ")";
        if (k < 1) return;
        var f = fall;
        fall = null;
        layer.removeChild(f.el);
        splash(f.x, f.y, f.w);
        if (f.first) {
            landed = elapsed;
            logo.style.opacity = "0";
            melt.style.visibility = "";
            drawLogo();
        } else {
            pour(f);
        }
        nextDrop = elapsed + 60 / Math.max(0.01, dropsPerMinute) * rand(0.5, 1.5);
    }

    // A later drop's paint: a blob where it landed and a few streams from it, running
    // down over the logo, over older paint and on down the page
    function pour(f) {
        drop(tctx, f.x, f.y, f.w * 0.55, f.w * 0.45, 0, 1);
        var n = Math.round(rand(2, 4));
        for (var i = 0; i < n && drips.length < MAX_ACTIVE + 4; i++) {
            var w = clamp(f.w * rand(0.25, 0.45), 4 * size, 14 * size);
            var x = f.x + (n > 1 ? i / (n - 1) - 0.5 : 0) * f.w * 0.8 + rand(-0.1, 0.1) * f.w;
            add(x, f.y, w, false, 0).logo = true;
        }
    }

    // Droplets thrown out around where a drop of width w hit, stretched away from it
    function splash(x, y, w) {
        var k = w / (logoW * 0.42);
        var n = Math.round(rand(22, 32) * k);
        for (var i = 0; i < n; i++) {
            var a = rand(0, TWO_PI);
            var ux = Math.cos(a);
            var uy = Math.sin(a);
            var f = Math.pow(Math.random(), 0.7);
            var dist = w * (1 + 1.7 * f);
            var r = size * rand(1, 3.4) * (1.5 - f) * Math.sqrt(k);
            drop(tctx, x + ux * dist, y + uy * dist * 0.75, r, r * rand(1.2, 2.4), ux, uy);
        }
    }

    // --- Trails ---

    // Match the trails canvas to the page width, copying the paint across
    function sizeTrails() {
        var w = layer.clientWidth;
        if (w === W && H) return false;
        var h = Math.round(PAGE_SCREENS * window.innerHeight);
        var d = Math.min(SOFT, Math.sqrt(MAX_PIXELS / (w * h)));
        var old = null;
        if (W && H) {
            old = document.createElement("canvas");
            old.width = trails.width;
            old.height = trails.height;
            old.getContext("2d").drawImage(trails, 0, 0);
        }
        var oldW = W;
        var oldH = H;
        trails.style.height = h + "px";
        trails.width = Math.round(w * d);
        trails.height = Math.round(h * d);
        W = w;
        H = h;
        tdpr = d;
        tctx.setTransform(d, 0, 0, d, 0, 0);
        if (old) tctx.drawImage(old, 0, 0, oldW, oldH);
        tctx.lineCap = "round";
        return true;
    }

    function resize() {
        if (!sizeTrails()) return;
        var x0 = logoX;
        var y0 = logoY;
        var w0 = logoW;
        var l0 = lineY;
        measure();
        if (Math.abs(logoX - x0) + Math.abs(logoY - y0) + Math.abs(logoW - w0) + Math.abs(lineY - l0) < 2) {
            drawLogo();
            return;
        }
        // The logo or the header line moved, so the paint no longer lines up: wipe it,
        // and while the day lasts let a new drop fall
        drips.forEach(function (d) { layer.removeChild(d.head); });
        drips = [];
        ledges = false;
        tctx.clearRect(0, 0, W, H);
        if (spawning) {
            buildLogo();
            measure();
            dropIn(true);
            loop();
        } else {
            if (fall) layer.removeChild(fall.el);
            fall = null;
            meltDone = true;
            layer.style.display = "none";
            logo.style.opacity = "";
        }
    }

    function onResize() {
        clearTimeout(resizeTimer);
        resizeTimer = setTimeout(resize, 200);
    }

    function stroke(x0, y0, x1, y1, w, color) {
        tctx.lineWidth = w;
        tctx.strokeStyle = color;
        tctx.beginPath();
        tctx.moveTo(x0, y0);
        tctx.lineTo(x1, y1);
        tctx.stroke();
    }

    // Paint the piece of trail since the last one on top of older paint: the body with
    // round ends, then two soft lighter bands on the lit side for a matte, rounded look.
    // The bands run from the point before last, since this body's round end covered the
    // end of the last piece's bands, so the trail stays one smooth line.
    function paintSeg(d) {
        var vx = d.x - d.lx;
        var vy = d.y - d.ly;
        var len = Math.sqrt(vx * vx + vy * vy) || 1;
        var px = -vy / len * d.side;
        var py = vx / len * d.side;
        // Change the lit side only on a clear turn, not back and forth
        if (px * LX + py * LY < -0.25) {
            d.side = -d.side;
            px = -px;
            py = -py;
        }
        var w = d.w;
        stroke(d.lx, d.ly, d.x, d.y, w, pal.body);
        tctx.lineCap = "butt";
        tctx.lineJoin = "round";
        if (w >= 3) band(d, px * w * 0.1, py * w * 0.1, w * 0.7, pal.mid);
        if (w >= 5) band(d, px * w * 0.17, py * w * 0.17, w * 0.34, pal.light);
        tctx.lineCap = "round";
    }

    function band(d, ox, oy, w, color) {
        tctx.lineWidth = w;
        tctx.strokeStyle = color;
        tctx.beginPath();
        tctx.moveTo(d.bx + ox, d.by + oy);
        tctx.lineTo(d.lx + ox, d.ly + oy);
        tctx.lineTo(d.x + ox, d.y + oy);
        tctx.stroke();
    }

    // --- Drips ---

    function add(x, y, w, ledge, dx) {
        var m = Math.sqrt(gx * gx + gy * gy) || 1;
        var vol = window.innerHeight * rand(0.3, 1.6);
        var head = document.createElement("i");
        head.className = "drip-head";
        layer.appendChild(head);
        var d = {
            x: x,
            y: y,
            lx: x,
            ly: y,
            bx: x,
            by: y,
            w0: w,
            w: w,
            vol0: vol,
            vol: vol,
            speed: ledge ? LEDGE_SPEED * rand(0.85, 1.15) : rand(18, 45),
            dx: ledge ? dx : gx / m,
            dy: ledge ? 0 : gy / m,
            ledge: ledge,
            stall: 0,
            nextStall: rand(0.4, 2.5),
            run: 0,
            phase: rand(0, 6),
            side: 1,
            head: head
        };
        // Lit side of the trail: the one facing the light
        if (-d.dy * LX + d.dx * LY < 0) d.side = -1;
        drips.push(d);
        placeHead(d);
        return d;
    }

    // The head: a drop a little wider than the trail and longer along its way
    function placeHead(d) {
        var wx = Math.max(3, d.w * (d.ledge ? 1.15 : 1.2));
        var wy = Math.max(3.5, d.w * (d.ledge ? 1.3 : 1.55));
        var cx = d.x - d.dx * wy * 0.25;
        var cy = d.y - d.dy * wy * 0.25;
        d.head.style.transform = "translate(" + cx.toFixed(1) + "px," + cy.toFixed(1) + "px) rotate(" +
            Math.atan2(-d.dx, d.dy).toFixed(3) + "rad) scale(" + (wx / HEAD).toFixed(3) + "," + (wy / HEAD).toFixed(3) + ")";
    }

    // Tongue tip on the page
    function tongueTip(t) {
        var tip = tipLocal(t, meltP());
        return { x: logoX - pad + tip.x, y: logoY - pad + tip.y };
    }

    // Starts inside the tongue, as wide as it, so the paint runs on out of it
    function tongueDrip(t) {
        var tip = tongueTip(t);
        var w = clamp(2 * (t.s * rand(1.55, 1.75) + SPREAD * spreadP()) * sc, 4 * size, 14 * size);
        add(tip.x, tip.y - Math.max(w, t.s * sc) * 1.2, w, false, 0).logo = true;
    }

    function startLedges(x) {
        ledges = true;
        ledgeMin = ledgeMax = x;
        add(x, lineY, ledgeW, true, 1);
        add(x, lineY, ledgeW, true, -1);
    }

    function ledgeDrip() {
        var x = rand(ledgeMin, ledgeMax);
        var y = lineY + ledgeW * 0.3;
        var w = size * (7 + 10 * Math.pow(Math.random(), 1.5));
        // The ledge flares out into the drip
        var h = w * 0.5;
        var f = w * 0.5;
        var l = w * 1.2;
        tctx.fillStyle = pal.body;
        tctx.beginPath();
        tctx.moveTo(x - h - f, lineY);
        tctx.lineTo(x - h - f, y);
        tctx.bezierCurveTo(x - h - f * 0.4, y, x - h, y + l * 0.4, x - h, y + l);
        tctx.lineTo(x + h, y + l);
        tctx.bezierCurveTo(x + h, y + l * 0.4, x + h + f * 0.4, y, x + h + f, y);
        tctx.lineTo(x + h + f, lineY);
        tctx.closePath();
        tctx.fill();
        add(x, y, w, false, 0);
    }

    function spawnOne() {
        var flowing = tongues.filter(function (t) { return t.released; });
        if (ledges && ledgeMax - ledgeMin > 20 && (!flowing.length || Math.random() < 0.75)) {
            ledgeDrip();
            return true;
        }
        if (flowing.length) {
            tongueDrip(flowing[Math.floor(Math.random() * flowing.length)]);
            return true;
        }
        return false;
    }

    // Seconds until the next drip; rates count per 1000 px of width
    function gap() {
        var mean = meltT() < OPENING_S
            ? OPENING_S / Math.max(1, openingDrips * W / 1000)
            : 60 / Math.max(0.01, perMinute * W / 1000);
        return mean * rand(0.4, 1.6);
    }

    function spawnDue() {
        while (spawning && elapsed >= nextDue) {
            if (drips.length >= MAX_ACTIVE || !spawnOne()) {
                nextDue = elapsed + 1;
                return;
            }
            nextDue += gap();
        }
    }

    // Move one drip and paint the new piece of its trail; false once it is done
    function step(d, dt) {
        var m = Math.sqrt(gx * gx + gy * gy);
        var v;
        if (d.ledge) {
            v = d.speed;
        } else {
            if (m > 0.05) {
                var k = Math.min(1, 3 * dt);
                d.dx += (gx / m - d.dx) * k;
                d.dy += (gy / m - d.dy) * k;
            }
            d.dx += (Math.random() - 0.5) * 0.7 * dt;
            d.dy += (Math.random() - 0.5) * 0.7 * dt;
            var n = Math.sqrt(d.dx * d.dx + d.dy * d.dy) || 1;
            d.dx /= n;
            d.dy /= n;
            // Slower as the paint runs out, still when the screen lies flat
            v = d.speed * Math.max(0, (m - 0.12) / 0.88) * (0.35 + 0.65 * d.vol / d.vol0);
        }
        // Stop and go
        if (d.stall > 0) {
            d.stall -= dt;
            v *= 0.08;
        } else {
            d.nextStall -= dt;
            if (d.nextStall <= 0) {
                d.stall = rand(0.15, 0.9);
                d.nextStall = rand(0.4, 2.5);
            }
        }

        var len = v * dt;
        if (len > 0) {
            d.x += d.dx * len;
            d.y += d.dy * len;
            if (d.ledge) {
                ledgeMin = Math.max(0, Math.min(ledgeMin, d.x));
                ledgeMax = Math.min(W, Math.max(ledgeMax, d.x));
            } else {
                d.vol -= len;
                d.run += len;
                // Thinner as it runs dry, slightly uneven along the way
                d.w = d.w0 * (0.8 + 0.2 * Math.max(0, d.vol) / d.vol0) * (1 + 0.1 * Math.sin(d.run * 0.04 + d.phase));
            }
            // In pieces of about half the width, hidden under the head until painted
            var ex = d.x - d.lx;
            var ey = d.y - d.ly;
            var piece = Math.max(1.5, d.w * 0.6);
            if (ex * ex + ey * ey >= piece * piece) {
                paintSeg(d);
                d.bx = d.lx;
                d.by = d.ly;
                d.lx = d.x;
                d.ly = d.y;
            }
            placeHead(d);
            // The first paint from the logo to reach the header line runs along it
            if (d.logo && !ledges && d.y >= lineY) startLedges(d.x);
        }

        if (d.x < -10 || d.x > W + 10 || d.y < -10 || d.y > H + 10) return false;
        if (!d.ledge && d.vol <= 0) {
            drop(tctx, d.x - d.dx * d.w * 0.2, d.y - d.dy * d.w * 0.2, d.w * 0.62, d.w * 0.8, d.dx, d.dy);
            return false;
        }
        return true;
    }

    // --- Loop ---

    function frame(ts) {
        raf = 0;
        if (lastTs) acc += (ts - lastTs) / 1000;
        lastTs = ts;
        if (acc >= frameStep * 0.9) {
            var dt = Math.min(acc, 0.1);
            acc = 0;
            elapsed += dt;
            if (fall) {
                fallStep();
            } else if (!meltDone) {
                meltStep();
            }
            spawnDue();
            dropDue();
            for (var i = drips.length - 1; i >= 0; i--) {
                if (!step(drips[i], dt)) {
                    layer.removeChild(drips[i].head);
                    drips.splice(i, 1);
                }
            }
        }
        loop();
    }

    // Run frames while anything moves; otherwise sleep until the next drip is due
    function loop() {
        if (drips.length || !meltDone || fall) {
            if (!raf) raf = window.requestAnimationFrame(frame);
            return;
        }
        lastTs = 0;
        acc = 0;
        if (!spawning) {
            finish();
        } else if (!sleepTimer) {
            sleepTimer = setTimeout(wake, Math.max(0, (Math.min(nextDue, nextDrop) - elapsed) * 1000));
        }
    }

    function wake() {
        sleepTimer = null;
        if (!spawning) return;
        elapsed = Math.max(elapsed, Math.min(nextDue, nextDrop));
        spawnDue();
        dropDue();
        loop();
    }

    // --- Tilt ---

    function onTilt(e) {
        if (e.beta == null || e.gamma == null) return;
        var b = e.beta * RAD;
        var c = e.gamma * RAD;
        // Gravity in the screen plane in portrait, then turned with the screen
        var x = Math.sin(c) * Math.cos(b);
        var y = Math.sin(b);
        var so = window.screen && window.screen.orientation;
        var a = (so && typeof so.angle === "number" ? so.angle : Number(window.orientation) || 0) * RAD;
        var sx = x * Math.cos(a) + y * Math.sin(a);
        var sy = y * Math.cos(a) - x * Math.sin(a);
        gx += (sx - gx) * 0.2;
        gy += (sy - gy) * 0.2;
    }

    // iOS: the permission prompt needs a tap; a tap that does not count (a scroll) tries again
    function ask() {
        if (asking) return;
        asking = true;
        window.DeviceOrientationEvent.requestPermission().then(function (state) {
            document.removeEventListener("touchend", ask);
            if (state === "granted" && spawning) window.addEventListener("deviceorientation", onTilt);
        }, function () {
            asking = false;
        });
    }

    function listenTilt() {
        var DOE = window.DeviceOrientationEvent;
        if (!DOE || !window.matchMedia || !window.matchMedia("(pointer: coarse)").matches) return;
        if (typeof DOE.requestPermission === "function") {
            document.addEventListener("touchend", ask);
        } else {
            window.addEventListener("deviceorientation", onTilt);
        }
    }

    // --- Start and stop ---

    function finish() {
        window.removeEventListener("deviceorientation", onTilt);
        document.removeEventListener("touchend", ask);
    }

    function start() {
        if (!window.Path2D) return;
        layer = document.createElement("div");
        layer.id = "drip-layer";
        layer.setAttribute("aria-hidden", "true");
        trails = document.createElement("canvas");
        trails.id = "drip-trails";
        melt = document.createElement("canvas");
        melt.id = "drip-logo";
        layer.appendChild(trails);
        layer.appendChild(melt);
        document.body.appendChild(layer);
        tctx = trails.getContext("2d");
        mctx = melt.getContext("2d");
        if (!tctx || !mctx) return;
        pal = readPal();
        buildLogo();
        sizeTrails();
        measure();
        window.addEventListener("resize", onResize);
        watchTheme();
        listenTilt();
        spawning = true;
        started = true;
        dropIn(true);
        loop();
    }

    // No new drips from time t on; the running ones finish
    function stopAt(t) {
        if (!started) return;
        var left = t - Date.now();
        if (left > 0) {
            setTimeout(function () { stopAt(t); }, Math.min(left, HOUR));
            return;
        }
        spawning = false;
        if (sleepTimer) {
            clearTimeout(sleepTimer);
            sleepTimer = null;
        }
        loop();
    }

    function begin() {
        var now = Date.now();
        if (!forced && now < from) {
            setTimeout(begin, Math.min(from - now, HOUR));
            return;
        }
        if (!forced && now >= until) return;
        setTimeout(function () {
            if (!forced && Date.now() >= until) return;
            start();
            if (!forced && until !== Infinity) stopAt(until);
        }, startDelay * 1000);
    }

    begin();
})();
