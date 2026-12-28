// カテゴリの選択肢を、選ばれている区分のものだけにする。
// 入力の誤りは調べない（サーバーが調べる）。
"use strict";

const form = document.querySelector(".record-form");
const category = form.querySelector("select[name=category]");
const groups = [...category.querySelectorAll("optgroup")];

function showMatchingGroups() {
  const checked = form.querySelector("input[name=kind]:checked");
  for (const group of groups) {
    if (checked && group.dataset.kind !== checked.value) {
      group.remove();
    } else if (!group.isConnected) {
      category.append(group);
    }
  }
}

for (const radio of form.querySelectorAll("input[name=kind]")) {
  radio.addEventListener("change", () => {
    showMatchingGroups();
    category.value = "";
  });
}

// 画面を開いたときは、選ばれているカテゴリを変えない
showMatchingGroups();
