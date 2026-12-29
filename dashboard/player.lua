-- The keys on the video player (dashcam.py starts it), for a finger: how far it is, how long it is, what is left, a bar to drag, ten seconds
-- back and forward, from the start, slower, close. They go away while it plays; a tap on the picture brings them back.
local o = mp.create_osd_overlay("ass-events")
local W, H, k = 0, 0, 1                 -- the window in pixels; pixels for one point on a screen 800 points high
local keys, bar = {}, nil               -- where the keys and the bar are
local shown, hide, held, resume = true, nil, nil, false
local REST = 5                          -- seconds without a touch, then the keys go

local function num(p) return mp.get_property_number(p) or 0 end

local function clock(s)
    s = math.max(0, math.floor(s + 0.5))
    return s >= 3600 and string.format("%d:%02d:%02d", s / 3600, s / 60 % 60, s % 60) or string.format("%d:%02d", s / 60, s % 60)
end

local function box(x0, y0, x1, y1, colour, alpha)
    return string.format("{\\an7\\pos(0,0)\\bord0\\shad0\\1c&H%s&\\1a&H%s&\\p1}m %d %d l %d %d l %d %d l %d %d{\\p0}", colour, alpha, x0, y0, x1, y0, x1, y1, x0, y1)
end

local function text(x, y, size, how, words, colour)
    return string.format("{\\an%d\\pos(%d,%d)\\fs%d\\fnBarlow Medium\\bord0\\shad0\\1c&H%s&}%s", how, x, y, size, colour or "FFFFFF", words)
end

local function ended() return mp.get_property_bool("eof-reached") or false end

local function draw()
    W, H = mp.get_osd_size()
    if not W or W < 1 then return end
    k = H / 800
    if not shown then
        o:remove()
        mp.set_property_number("sub-pos", 100)
        return
    end
    local high, long, at, out = 150 * k, num("duration"), num("time-pos"), {}
    if held then at = held end
    mp.set_property_number("sub-pos", 100 * (1 - high / H))
    out[#out + 1] = box(0, H - high, W, H, "2B2411", "18")
    local y, x0, x1 = H - high + 34 * k, 110 * k, W - 150 * k
    bar = {x0 = x0, x1 = x1, y0 = H - high, y1 = H - high + 66 * k}
    out[#out + 1] = text(18 * k, y, 30 * k, 4, clock(at))
    out[#out + 1] = text(W - 18 * k, y, 30 * k, 6, clock(long - at) .. " left")
    local x = x0 + (x1 - x0) * (long > 0 and math.min(1, at / long) or 0)
    out[#out + 1] = box(x0, y - 5 * k, x1, y + 5 * k, "8A7F6B", "00")
    out[#out + 1] = box(x0, y - 5 * k, x, y + 5 * k, "FFFFFF", "00")
    out[#out + 1] = box(x - 8 * k, y - 19 * k, x + 8 * k, y + 19 * k, "FFFFFF", "00")
    local many, nth = num("playlist-count"), num("playlist-pos-1")
    local names = {{"close", "Close"}, {"start", "From the start"}, {"back", "10 s back"},
        {"play", ended() and "Again" or mp.get_property_bool("pause") and "Play" or "Pause"}, {"on", "10 s on"}, {"slow", num("speed") < 1 and "Normal speed" or "Slow"}}
    if many > 1 then
        table.insert(names, 3, {"before", "Previous"})
        names[#names + 1] = {"next", "Next"}
    end
    keys = {}
    local gap, top = 8 * k, H - high + 72 * k
    local wide = (W - 28 * k - gap * (#names - 1)) / #names
    for i, n in ipairs(names) do
        local a = 14 * k + (i - 1) * (wide + gap)
        local main = n[1] == "play"
        keys[#keys + 1] = {name = n[1], x0 = a, x1 = a + wide, y0 = top, y1 = H - 12 * k}
        out[#out + 1] = box(a, top, a + wide, H - 12 * k, main and "F5F5F3" or "54483A", "00")
        out[#out + 1] = text(a + wide / 2, (top + H - 12 * k) / 2, 25 * k, 5, n[2], main and "2B2411" or "FFFFFF")
    end
    local head = "Length " .. clock(long) .. (many > 1 and string.format("   Part %d of %d", nth, many) or "")
    out[#out + 1] = box(0, 0, 14 * k * (many > 1 and 21 or 12), 44 * k, "2B2411", "18")
    out[#out + 1] = text(16 * k, 22 * k, 25 * k, 4, head)
    o.res_x, o.res_y, o.data = W, H, table.concat(out, "\n")
    o:update()
end

local function wake()
    shown = true
    if hide then hide:kill() end
    hide = mp.add_timeout(REST, function()
        if held or mp.get_property_bool("pause") or ended() then return end
        shown = false
        draw()
    end)
    draw()
end

local function go(to)
    mp.commandv("seek", math.max(0, to), "absolute+exact")
end

local act = {
    close = function() mp.commandv("quit") end,
    start = function() go(0); mp.set_property_bool("pause", false) end,
    back = function()
        if num("time-pos") < 2 and num("playlist-pos") > 0 then mp.commandv("playlist-prev") else go(num("time-pos") - 10) end
        mp.set_property_bool("pause", false)
    end,
    on = function()
        if num("time-pos") + 10 < num("duration") then go(num("time-pos") + 10)
        elseif num("playlist-pos-1") < num("playlist-count") then mp.commandv("playlist-next")
        else go(num("duration") - 0.2) end
    end,
    play = function()
        if ended() then go(0); mp.set_property_bool("pause", false) else mp.commandv("cycle", "pause") end
    end,
    slow = function() mp.set_property_number("speed", num("speed") < 1 and 1 or 0.25) end,
    before = function() mp.commandv("playlist-prev") end,
    next = function() mp.commandv("playlist-next") end,
}

local function inside(b, x, y) return b and x >= b.x0 and x <= b.x1 and y >= b.y0 and y <= b.y1 end

local function pull(x)
    held = num("duration") * math.min(1, math.max(0, (x - bar.x0) / (bar.x1 - bar.x0)))
    mp.commandv("seek", held, "absolute+keyframes")
    draw()
end

mp.add_forced_key_binding("MBTN_LEFT", "finger", function(e)
    local p = mp.get_property_native("mouse-pos") or {x = 0, y = 0}
    if e.event == "down" then
        if not shown then wake(); return end
        if p.y >= H - 150 * k and inside({x0 = 0, x1 = W, y0 = bar.y0, y1 = bar.y1}, p.x, p.y) then
            resume = not mp.get_property_bool("pause") or ended()
            mp.set_property_bool("pause", true)
            pull(p.x)
            return
        end
        for _, b in ipairs(keys) do
            if inside(b, p.x, p.y) then act[b.name](); wake(); return end
        end
        if p.y < H - 150 * k then
            if mp.get_property_bool("pause") or ended() then wake() else shown = false; draw() end
        end
    elseif e.event == "up" and held then
        local to = held
        held = nil
        go(to)
        mp.set_property_bool("pause", not resume)
        wake()
    end
end, {complex = true})
mp.add_forced_key_binding("MBTN_LEFT_DBL", "twice", function() end)
mp.observe_property("mouse-pos", "native", function(_, p) if held and p then pull(p.x) end end)
for _, p in ipairs({"pause", "duration", "eof-reached", "osd-dimensions", "speed", "playlist-pos"}) do
    mp.observe_property(p, "native", function() if shown then draw() end end)
end
mp.observe_property("eof-reached", "bool", function(_, v) if v then wake() end end)
mp.add_periodic_timer(0.25, function() if shown and not held then draw() end end)
mp.register_event("file-loaded", wake)
