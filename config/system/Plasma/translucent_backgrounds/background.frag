#version 140

#include "colormanagement.glsl"
#include "saturation.glsl"

// The window as KWin drew it, its opacity (windowOpacity) already applied.
uniform sampler2D sampler;
uniform vec4 modulation;
uniform float windowOpacity;
uniform bool solidPanel;

in vec2 texcoord0;

out vec4 fragColor;

// Breeze Dark's backgrounds go up to 0.19 (their brightest channel); what is
// brighter turns solid gradually, so the edges of text stay smooth.
const float BACKGROUND = 0.2;
const float FOREGROUND = 0.4;

void main()
{
    vec4 tex = texture(sampler, texcoord0);

    vec3 color = tex.rgb / max(tex.a, 0.001);
    float foreground = smoothstep(BACKGROUND, FOREGROUND, max(color.r, max(color.g, color.b)));
    // Undo the window's opacity; never above 1, if it has just changed.
    float solid = min(1.0 / windowOpacity, 1.0 / max(tex.a, 0.001));
    tex *= mix(1.0, solid, foreground);

    // The panel's background, 90 % opaque (its shadow is much less), made solid.
    if (solidPanel && tex.a > 0.8) {
        tex = vec4(color, 1.0);
    }

    // The rest is what KWin's own shader does.
    tex = encodingToNits(tex, sourceNamedTransferFunction, sourceTransferFunctionParams.x, sourceTransferFunctionParams.y);
    tex.rgb = (colorimetryTransform * vec4(tex.rgb, 1.0)).rgb;
    tex = adjustSaturation(tex);
    tex *= modulation;
    tex.rgb = doTonemapping(tex.rgb);
    fragColor = nitsToDestinationEncoding(tex);
}
