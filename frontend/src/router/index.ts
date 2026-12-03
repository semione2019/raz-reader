import { createRouter, createWebHistory } from "vue-router";
import BookshelfView from "../views/BookshelfView.vue";
import ImporterView from "../views/ImporterView.vue";
import LoginView from "../views/LoginView.vue";
import ParentStatsView from "../views/ParentStatsView.vue";
import ReaderView from "../views/ReaderView.vue";

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/login", name: "login", component: LoginView },
    { path: "/", name: "bookshelf", component: BookshelfView },
    { path: "/import/:bookId?", name: "import", component: ImporterView },
    { path: "/read/:bookId", name: "reader", component: ReaderView },
    { path: "/parent", name: "parent", component: ParentStatsView },
  ],
});
