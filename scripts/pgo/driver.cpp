// Linked only into experimental builds. Enter after main() sets up its window.
#include "main_widget.h"
#include "pdf_view_opengl_widget.h"
#include "pdf_renderer.h"
#include "document_view.h"
#include "document.h"
#include <QAbstractItemView>
#include <QCryptographicHash>
#include <QJsonArray>
#include <QJsonDocument>
#include <QLineEdit>
#include <QScreen>
#include <QAbstractProxyModel>
#include <QPointer>
#include <QTest>
#include <QWindow>

extern std::vector<MainWidget*> windows;

static double now() {
    timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000.0 + t.tv_nsec / 1e6;
}

static void require(bool ok, const char* message) {
    if (!ok) { fprintf(stderr, "Workload failed at %s\n", message); std::abort(); }
}

template<class Predicate>
static void until(Predicate ready, const char* operation) {
    double start = now();
    while (!ready()) {
        require(now() - start < 120000, operation);
        QTest::qWait(2);
    }
}

class PgoDriver {
    MainWidget* w = windows.at(0);
    PdfViewOpenGLWidget* gl = w->opengl_widget;
    DocumentView* view = w->main_document_view;
    Document* doc() { return view->get_document(); }
    int page() { return view->get_center_page_number(); }
    int frames = 0;
    double last = 0;
    QJsonObject metrics;
    QJsonArray checks;
    QJsonArray intervals;

    void sample(QString key, double ms) {
        auto a = metrics[key].toArray();
        a.append(ms);
        metrics[key] = a;
    }

    // A fallback texture at another zoom must never count as ready.
    bool ready() {
        if (!doc() || !gl->isVisible() || !w->windowHandle()->isExposed()) return false;
        std::vector<int> pages;
        view->get_visible_pages(view->get_view_height(), pages);
        auto r = w->pdf_renderer;
        std::lock_guard lock(r->cached_response_mutex);
        for (int p : pages) {
            bool found = false;
            for (const auto& entry : r->cached_responses) {
                const auto& req = entry.request;
                if (entry.texture && !entry.invalid && !entry.pending && req.page == p &&
                    req.path == doc()->get_path() && req.zoom_level == view->get_zoom_level() &&
                    req.display_scale == gl->devicePixelRatioF() && req.slice_index == -1 &&
                    req.should_render_annotations == doc()->should_render_pdf_annotations()) {
                    found = true;
                    break;
                }
            }
            if (!found) return false;
        }
        return !pages.empty();
    }

    void render(double start, QString key = "render") {
        int before = frames;
        gl->update();
        until([&]{ return frames > before && ready(); }, "frame");
        sample(key, now() - start);
        checks.append(page());
    }

    void type(QString text) { QTest::keyClicks(w, text); }
    void escape() { w->handle_escape(); }
    void jump(int p) {
        double start = now();
        type(QString::number(p + 1) + "gg");
        render(start);
        require(std::abs(page() - p) <= 1, "page jump");
    }

    void scroll() {
        auto y = view->get_offset_y();
        last = now();
        for (int i = 0; i < 16; ++i) {
            QPoint pos = w->rect().center();
            QWheelEvent event(pos, w->mapToGlobal(pos), {}, QPoint(0, i < 13 ? -120 : 120),
                              Qt::NoButton, Qt::NoModifier, Qt::NoScrollPhase, false);
            QApplication::sendEvent(w, &event);
            QTest::qWait(i < 5 ? 18 : 5);
        }
        render(now(), "scroll_finish");
        last = 0;
        require(view->get_offset_y() != y, "scroll");
    }

    void toc(int index) {
        const auto& names = doc()->get_flat_toc_names();
        require(!names.empty(), "outline");
        int i = (index * 17 + 5) % names.size();
        QString filter = QString::fromStdWString(names[i]).trimmed().left(14);
        double start = now();
        type("t");
        until([&]{ return !w->current_widget_stack.empty(); }, "TOC");
        auto selector = w->current_widget_stack.back();
        auto input = selector->findChild<QLineEdit*>();
        auto list = selector->findChild<QAbstractItemView*>();
        require(input && list, "selector");
        until([&]{ return input->isVisible() && list->isVisible(); }, "TOC visible");
        sample("toc_open", now() - start);
        start = now();
        input->setText(filter);
        until([&]{ return list->model()->rowCount() > 0 &&
                          list->model()->rowCount() < int(names.size()); }, "filter");
        sample("toc_filter", now() - start);
        list->setCurrentIndex(list->model()->index(0, 0));
        auto proxy = qobject_cast<QAbstractProxyModel*>(list->model());
        require(proxy, "TOC model");
        int row = proxy->mapToSource(list->currentIndex()).row();
        int destination = doc()->get_flat_toc_pages().at(row);
        QPointer<QWidget> popup(selector);
        start = now();
        QTest::keyClick(input, Qt::Key_Return);
        until([&]{ return !popup || !popup->isVisible(); }, "chapter");
        render(start, "toc_jump");
        require(std::abs(page() - destination) <= 1, "chapter destination");
    }

    void submit(QString text) {
        auto edit = w->text_command_line_edit;
        require(edit->isVisible(), "command input");
        QTest::keyClicks(edit, text);
        QTest::keyClick(edit, Qt::Key_Return);
    }

    void search(QString term) {
        until([&]{ return doc()->is_super_fast_index_ready(); }, "search index");
        type("/");
        double start = now();
        submit(term);
        bool seen = false;
        until([&]{
            std::lock_guard lock(gl->search_results_mutex);
            require(!gl->is_search_cancelled, "search dispatch");
            if (!seen && !gl->search_results.empty()) {
                sample("first_result", now() - start);
                seen = true;
            }
            return !gl->is_searching;
        }, "search");
        sample("search", now() - start);
        QJsonArray matches;
        for (const auto& hit : gl->search_results) matches.append(hit.page);
        checks.append(matches);
        if (term == "qzxvabsent") require(!seen, "absent term");
        if (seen) {
            type("n");
            render(now(), "result_jump");
            require(gl->get_current_search_result().has_value(), "result");
        }
        escape();
    }

    void highlight() {
        auto count = doc()->get_highlights().size();
        for (int attempt = 0; attempt < 8; ++attempt) {
            jump(24 + attempt);
            auto text = doc()->get_stext_with_page_number(page());
            for (auto block = text ? text->first_block : nullptr; block; block = block->next) {
                if (block->type != FZ_STEXT_BLOCK_TEXT) continue;
                for (auto line = block->u.t.first_line; line; line = line->next) {
                    auto box = line->bbox;
                    float y = (box.y0 + box.y1) / 2;
                    auto a = DocumentPos{page(), box.x0 + 1, y}.to_window(view);
                    auto b = DocumentPos{page(), box.x1 - 1, y}.to_window(view);
                    if (b.x - a.x < 100 || a.x < 10 || b.x >= gl->width() ||
                        a.y < 60 || a.y > gl->height() - 60) continue;
                    QPoint end(b.x, b.y);
                    QTest::mousePress(w, Qt::LeftButton, {}, QPoint(a.x, a.y));
                    QMouseEvent move(QEvent::MouseMove, end, w->mapToGlobal(end),
                                     Qt::NoButton, Qt::LeftButton, {});
                    QApplication::sendEvent(w, &move);
                    QTest::mouseRelease(w, Qt::LeftButton, {}, end);
                    if (w->get_selected_text().empty()) continue;
                    type("ha");
                    require(doc()->get_highlights().size() == count + 1, "highlight");
                    checks.append(int(count + 1));
                    escape();
                    return;
                }
            }
        }
        require(false, "text selection");
    }

public:
    void run() {
        require(QGuiApplication::platformName() == "wayland", "Wayland");
        auto connection = QObject::connect(gl, &QOpenGLWidget::frameSwapped, [this]{
            ++frames;
            if (last) {
                double t = now();
                intervals.append(t - last);
                last = t;
            }
        });
        render(qgetenv("PGO_START").toDouble(), "startup");
        require(w->visual_scroll_mode, "preferences");
        auto screen = w->screen();
        QJsonArray geometry{gl->width(), gl->height(), gl->devicePixelRatioF(),
                            screen->name(), screen->refreshRate()};
        auto image = gl->grabFramebuffer().convertToFormat(QImage::Format_RGB32);
        require(!image.isNull(), "readback");
        checks.append(QString(QCryptographicHash::hash(
            QByteArrayView((const char*)image.constBits(), image.sizeInBytes()),
            QCryptographicHash::Sha256).toHex()));
        int index = 0;
        auto terms = qgetenv("PGO_TERMS").split(',');
        for (char action : qgetenv("PGO_TASKS")) {
            fprintf(stderr, "action %c\n", action);
            int target = 3 + (index * 47 + doc()->num_pages() / 4) % (doc()->num_pages() - 8);
            switch (action) {
            case 'w': scroll(); break;
            case 'k':
                jump(target);
                QTest::keyClick(w, Qt::Key_PageDown);
                render(now(), "page_down");
                QTest::keyClick(w, Qt::Key_Backspace);
                render(now(), "history");
                jump(target);
                break;
            case 't': toc(index); break;
            case 's': search(terms.takeFirst()); break;
            case 'z': {
                auto zoom = view->get_zoom_level();
                double start = now();
                type("-");
                render(start);
                require(zoom != view->get_zoom_level(), "zoom");
                start = now();
                type("=");
                render(start);
                break;
            }
            case 'h': highlight(); break;
            case 'b': {
                auto before = doc()->get_bookmarks().size();
                type("b");
                submit("test");
                require(doc()->get_bookmarks().size() == before + 1, "bookmark");
                auto portals = doc()->get_portals().size();
                type("p");
                jump(target);
                type("p");
                require(doc()->get_portals().size() == portals + 1, "portal");
                checks.append(int(portals + 1));
                break;
            }
            case 'd': {
                auto path = qEnvironmentVariable("PGO_NEXT").split('|').at(switches++).toStdWString();
                w->open_document(path);
                render(now(), "switch");
                require(doc()->get_path() == path, "switch");
                break;
            }
            default: require(false, "task");
            }
            ++index;
        }
        QTest::qWait(1500);
        require(geometry == QJsonArray{gl->width(), gl->height(), gl->devicePixelRatioF(),
                                     w->screen()->name(), w->screen()->refreshRate()}, "geometry");
        QObject::disconnect(connection);
        QFile out("result.json");
        require(out.open(QIODevice::WriteOnly), "output");
        out.write(QJsonDocument(QJsonObject{{"geometry", geometry}, {"checks", checks},
                  {"intervals", intervals}, {"metrics", metrics}}).toJson());
        out.close();
        w->close();
        QCoreApplication::quit();
    }
private:
    int switches = 0;
};

static void wait_for_main_loop() {
    // main() processes events once before parsing the document arguments.
    if (!QThread::currentThread()->loopLevel()) {
        QTimer::singleShot(0, wait_for_main_loop);
        return;
    }
    PgoDriver().run();
}

static void start_workload() {
    QTimer::singleShot(0, wait_for_main_loop);
}
Q_COREAPP_STARTUP_FUNCTION(start_workload)
