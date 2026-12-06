const notice = document.querySelector(".login-announcement");
if (typeof notice.showModal === "function") {
  notice.close();
  notice.showModal();
}
