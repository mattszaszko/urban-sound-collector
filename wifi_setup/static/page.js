// Optional extras: every form also works without JavaScript.
(function () {
  var password = document.getElementById("password");
  var reveal = document.getElementById("reveal");
  var open = document.getElementById("open");
  if (password && reveal) {
    reveal.hidden = false;
    reveal.addEventListener("click", function () {
      var show = password.type === "password";
      password.type = show ? "text" : "password";
      reveal.textContent = show ? reveal.dataset.hide : reveal.dataset.show;
    });
  }
  if (open) {
    var sync = function () { document.getElementById("password-field").hidden = open.checked; };
    open.addEventListener("change", sync);
    sync();
  }
})();
