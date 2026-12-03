(function () {
    "use strict";

    // Dynamically load swup and its head plugin from CDN
    function loadScript(src) {
        return new Promise(function (resolve, reject) {
            var s = document.createElement("script");
            s.src = src;
            s.onload = resolve;
            s.onerror = reject;
            document.head.appendChild(s);
        });
    }

    function initSwup() {
        if (typeof Swup === "undefined") return;

        var plugins = [];
        if (typeof SwupHeadPlugin !== "undefined") {
            // awaitAssets: a content page's own CSS has loaded before the page shows
            plugins.push(new SwupHeadPlugin({ awaitAssets: true }));
        }

        var swup = new Swup({
            containers: ["#swup-content"],
            plugins: plugins,
            animationSelector: '[class*="transition-"]',
        });

        // On phones, a menu link lands with the play button at the top of the screen
        var phone = window.matchMedia("(max-width: 768px)");
        swup.hooks.before("link:click", function (visit, args) {
            if (phone.matches && args.el.closest("#links-cell, #links-expanded")) {
                visit.scroll.target = "#player-section";
            }
        });

        // Content page scripts clean up on this event before the page is left
        swup.hooks.on("visit:start", function () {
            window.dispatchEvent(new CustomEvent("chunt:page-leave"));
        });

        // Re-init schedule content after each page swap
        swup.hooks.on("page:view", function () {
            if (typeof window.__initSchedule === "function") {
                window.__initSchedule();
            }
            if (typeof window.__initArchive === "function") {
                window.__initArchive();
            }
            if (typeof window.__initPageScripts === "function") {
                window.__initPageScripts();
            }

            // Update counter and document title
            if (typeof window.__initCounter === "function") {
                window.__initCounter();
            }
            if (typeof window.__updateDocTitle === "function") {
                window.__updateDocTitle();
            }

            // Update tz-row visibility based on current page
            updateTzRowVisibility();

            // Update collapsed nav link for current page
            updateCollapsedNav();

            // Focus management for accessibility
            var swupEl = document.getElementById("swup-content");
            if (swupEl) {
                swupEl.focus({ preventScroll: true });
            }

            // Announce page change to screen readers
            var announcer = document.getElementById("page-announce");
            if (announcer) {
                announcer.textContent = document.title;
            }

            // GoatCounter tracking on swap
            if (typeof window.goatcounter !== "undefined" && window.goatcounter.count) {
                window.goatcounter.count({
                    path: window.location.pathname,
                });
            }
        });

        // Set initial tz-row visibility
        updateTzRowVisibility();
    }

    function updateCollapsedNav() {
        var swupContent = document.getElementById("swup-content");
        if (!swupContent) return;
        var page = swupContent.getAttribute("data-page");
        var currentSlug = page === "home" ? "" : page;
        if (window.__setRecordPage) window.__setRecordPage(currentSlug);
        var pages = (window.SITE_CONFIG || {}).pages || [];
        var currentPage = null;
        for (var i = 0; i < pages.length; i++) {
            if (pages[i].slug === currentSlug) { currentPage = pages[i]; break; }
        }
        var defaultSlug = currentPage && currentPage.nav_default !== undefined ? currentPage.nav_default : "";
        var defaultPage = null;
        for (var j = 0; j < pages.length; j++) {
            if (pages[j].slug === defaultSlug) { defaultPage = pages[j]; break; }
        }
        if (!defaultPage) return;
        var quickLink = document.getElementById("links-quick");
        if (quickLink) {
            quickLink.href = "/" + (defaultPage.slug ? defaultPage.slug + "/" : "");
            quickLink.textContent = defaultPage.nav_name.toUpperCase();
        }
    }

    function updateTzRowVisibility() {
        var swupContent = document.getElementById("swup-content");
        var tzRow = document.getElementById("tz-row");
        if (!swupContent || !tzRow) return;
        var isHome = swupContent.getAttribute("data-page") === "home";
        tzRow.style.display = isHome ? "" : "none";
    }

    // Load swup scripts then initialize
    var basePath = (window.SITE_CONFIG.site.base_path || "") + "/static/js";
    loadScript(basePath + "/swup.min.js")
        .then(function () {
            return loadScript(basePath + "/swup-head-plugin.min.js");
        })
        .then(initSwup)
        .catch(function () {
            // swup failed to load — site works fine without it (full page navigations)
        });
})();
