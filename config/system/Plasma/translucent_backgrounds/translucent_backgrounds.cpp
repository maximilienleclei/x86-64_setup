// The windows that the translucent windows KWin script (translucent_windows/)
// makes translucent, it makes so as a whole, text and icons included. This
// KWin effect draws them with a shader (background.frag) that makes whatever
// isn't dark background solid again, close to how the panel looks.
// Plasma only knows a translucent panel and an "opaque" one, here 90 % opaque:
// the shader also makes that one solid when the script asks for it, by an
// opacity of its own (PANEL_SOLID).
//
// A plugin rather than a scripted effect: those only give a shader a snapshot
// of the window, whose contents then stay frozen. KWin loads a plugin only if
// it was built for its exact version; without it, the windows are translucent
// as a whole.

#include <effect/effecthandler.h>
#include <effect/effectwindow.h>
#include <effect/offscreeneffect.h>
#include <opengl/glshader.h>
#include <opengl/glshadermanager.h>

#include <QSet>

#include <cmath>

namespace KWin
{

class TranslucentBackgroundsEffect : public OffscreenEffect
{
    Q_OBJECT

public:
    TranslucentBackgroundsEffect()
        : m_shader(ShaderManager::instance()->generateShaderFromFile(
              ShaderTrait::MapTexture, QString(), QStringLiteral(":/translucent_backgrounds/background.frag")))
    {
        if (!m_shader) {
            return; // KWin logged why; the windows stay translucent as a whole
        }
        connect(effects, &EffectsHandler::windowAdded, this, &TranslucentBackgroundsEffect::watch);
        connect(effects, &EffectsHandler::windowDeleted, this, [this](EffectWindow *window) {
            m_windows.remove(window);
        });
        const auto windows = effects->stackingOrder();
        for (EffectWindow *window : windows) {
            watch(window);
        }
    }

    ~TranslucentBackgroundsEffect() override
    {
        effects->makeOpenGLContextCurrent(); // to free the shader
    }

    bool isActive() const override
    {
        return !m_windows.isEmpty();
    }

    // Last: the window is drawn here as the effects after this one draw it, and
    // the maximize animation, at its start, draws it as it was before.
    int requestedEffectChainPosition() const override
    {
        return 99;
    }

protected:
    void apply(EffectWindow *window, int, WindowPaintData &, WindowQuadList &) override
    {
        ShaderBinder binder(m_shader.get());
        m_shader->setUniform("windowOpacity", float(window->opacity()));
        m_shader->setUniform("solidPanel", int(window->isDock()));
    }

private:
    static constexpr double PANEL_SOLID = 0.98;

    void watch(EffectWindow *window)
    {
        connect(window, &EffectWindow::windowOpacityChanged, this, &TranslucentBackgroundsEffect::update);
        update(window);
    }

    // Only a translucent window, or a panel to make solid, is redirected: the
    // others cost nothing.
    void update(EffectWindow *window)
    {
        const double opacity = window->opacity();
        const bool translucent = window->isDock()
            ? std::abs(opacity - PANEL_SOLID) < 0.005
            : window->isNormalWindow() && opacity > 0.0 && opacity < 1.0;
        if (translucent == m_windows.contains(window)) {
            return;
        }
        if (translucent) {
            m_windows.insert(window);
            redirect(window);
            setShader(window, m_shader.get());
        } else {
            m_windows.remove(window);
            unredirect(window);
        }
    }

    std::unique_ptr<GLShader> m_shader;
    QSet<EffectWindow *> m_windows;
};

KWIN_EFFECT_FACTORY_SUPPORTED_ENABLED(TranslucentBackgroundsEffect, "metadata.json",
                                      return OffscreenEffect::supported();, return false;)

} // namespace KWin

#include "translucent_backgrounds.moc"
