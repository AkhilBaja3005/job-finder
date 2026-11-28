(function () {
  var states = [["normal", ""], ["empty data", "?empty"], ["first run", "?fresh"], ["signed out", "?signedout"], ["offline", "?signedout&offline"], ["session expired", "?signedout&expired"], ["update available", "?update"], ["browser missing", "?browser"], ["resume gaps", "?gaps"]];
  var cur = location.search || "";
  document.getElementById("dev-states").insertAdjacentHTML("beforeend", "<span id=\"dev-links\" hidden>" + states.map(function (x) {
    return '<a href="' + location.pathname + x[1] + '" style="margin-left:8px;color:' + (x[1] === cur ? "#7cc0ff" : "#aaa") + '">' + x[0] + "</a>";
  }).join("") + "</span>");
  var bar = document.getElementById("dev-states"); bar.style.cursor = "pointer"; bar.style.left = "auto"; bar.style.right = "8px"; bar.style.bottom = "8px"; bar.querySelector("b").addEventListener("click", function () { var l = document.getElementById("dev-links"); l.hidden = !l.hidden; });
})();
