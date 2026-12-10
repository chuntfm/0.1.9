(function () {
    "use strict";

    // Tap the logo TAPS times in a row and it grows two legs, stands up on the line
    // under the header and walks off the right edge of the screen. It stays away until
    // the page is reloaded. Runs with Reduce Motion too. Not during paint day, while
    // the logo is wet paint.
    //
    // The walking copy sits in #logo-walk-layer, which scrolls with the page and clips
    // at the screen edges. Its sizes are in em, with 1em = the logo's width.

    var link = document.getElementById("header-logo");
    var logo = document.getElementById("logo");
    var row = document.getElementById("header-row");
    if (!link || !logo || !row) return;

    var TAPS = 11;
    var TAP_GAP = 1500;   // ms; a longer pause starts the count again
    var STAND_MS = 750;   // standing up, then a short rest before the first step
    var SPEED = 2;        // logo widths per second
    var RISE = 0.08;      // how far the logo lifts when it stands up, in logo widths
    var MIN_LEGS = 0.2;   // leg length below the logo, in logo widths
    var MAX_LEGS = 0.4;

    var count = 0;
    var last = 0;
    var gone = false;

    link.addEventListener("click", function () {
        if (gone) return;
        var now = performance.now();
        count = now - last > TAP_GAP ? 1 : count + 1;
        last = now;
        if (count < TAPS) return;
        count = 0;
        if (document.getElementById("drip-layer")) return;
        gone = true;
        walkAway();
    });

    function walkAway() {
        var layer = document.createElement("div");
        layer.id = "logo-walk-layer";
        layer.setAttribute("aria-hidden", "true");

        var walker = document.createElement("div");
        walker.className = "logo-walker" + (logo.classList.contains("no-invert") ? " no-invert" : "");
        walker.innerHTML =
            '<div class="logo-walker-lift"><div class="logo-walker-bob">' +
            '<div class="logo-walker-leg"><div class="logo-walker-shoe"></div></div>' +
            '<div class="logo-walker-leg"><div class="logo-walker-shoe"></div></div>' +
            '<img alt=""></div></div>';
        layer.appendChild(walker);

        var img = walker.querySelector("img");
        img.onload = function () {
            img.onload = null;
            document.body.appendChild(layer);

            var box = logo.getBoundingClientRect();
            var origin = layer.getBoundingClientRect();
            var width = box.width;
            var left = box.left - origin.left;

            // The legs reach down to the line under the header and lift the logo a little
            var line = row.getBoundingClientRect().bottom -
                (parseFloat(window.getComputedStyle(row).borderBottomWidth) || 0);
            var gap = Math.max(0, line - box.bottom);
            var legs = Math.min(MAX_LEGS, Math.max(MIN_LEGS, gap / width + RISE)) * width;
            var drop = Math.min(gap, legs - RISE * width);

            walker.style.fontSize = width + "px";
            walker.style.setProperty("--legs", legs + "px");
            walker.style.left = left + "px";
            walker.style.top = (box.top - origin.top) + "px";
            layer.style.height = (box.bottom - origin.top + drop + 2) + "px";
            document.documentElement.classList.add("logo-gone");

            walker.offsetWidth;   // draw the sitting pose first
            walker.classList.add("up");
            walker.firstChild.style.transform = "translateY(" + (drop - legs) + "px)";

            setTimeout(function () {
                var x = 0;
                var prev = null;
                walker.classList.add("walking");

                function step(t) {
                    if (prev !== null) x += Math.min(t - prev, 100) / 1000 * SPEED * width;
                    prev = t;
                    walker.style.transform = "translateX(" + x + "px)";
                    if (left + x > layer.clientWidth) {
                        document.body.removeChild(layer);
                        return;
                    }
                    requestAnimationFrame(step);
                }
                requestAnimationFrame(step);
            }, STAND_MS);
        };
        img.src = logo.currentSrc || logo.src;
    }
})();
