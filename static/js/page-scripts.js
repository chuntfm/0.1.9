(function () {
    "use strict";

    // Runs a content page's own scripts (data-page-js, space-separated URLs)
    // each time the page is shown. They go inside #swup-content, so a Swup
    // swap removes the tags; the page cleans up on "chunt:page-leave".
    function initPageScripts() {
        var holder = document.querySelector("#swup-content [data-page-js]");
        if (!holder) return;
        var srcs = holder.getAttribute("data-page-js").split(" ");
        for (var i = 0; i < srcs.length; i++) {
            if (!srcs[i]) continue;
            var s = document.createElement("script");
            s.src = srcs[i];
            s.async = false;
            holder.appendChild(s);
        }
    }

    window.__initPageScripts = initPageScripts;
    initPageScripts();
})();
