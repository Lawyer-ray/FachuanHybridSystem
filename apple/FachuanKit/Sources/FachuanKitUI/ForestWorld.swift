import Foundation

/// 登录插画自己的小时钟。输入只有场景内的坐标，暂停期间不追帧，也没有跨窗口或跨账号的存档。
struct ForestWorld {
    enum Mood { case idle, running, watching, cuddling, eating, digging, sleeping }

    struct Ripple {
        let point: CGPoint
        let born: Double
    }

    struct Acorn {
        let source, destination: CGPoint
        let born: Double
        static let flight = 0.77

        func position(at time: Double, unit: CGFloat) -> CGPoint {
            let t = min(1, max(0, (time - born) / Self.flight))
            let bounce = max(0, time - born - Self.flight) / 0.24
            let lift = 0.34 * sin(.pi * t) + (bounce < 1 ? 0.14 * sin(.pi * bounce) : 0)
            return CGPoint(x: source.x + (destination.x - source.x) * t,
                           y: source.y + (destination.y - source.y) * t * t - lift * unit)
        }
    }

    private(set) var time = 0.0
    private(set) var mood = Mood.idle
    private(set) var since = 0.0
    private(set) var feet: CGPoint
    /// -1 朝左，0 正对观者，1 朝右。前扑只跟步速走，展尾单独响应互动。
    private(set) var turn = -1.0
    var facing: CGFloat { turn < 0 ? -1 : 1 }
    private(set) var gaze = CGPoint.zero
    private(set) var stride = 0.0
    private(set) var speed = 0.0
    private(set) var vertical = 0.0
    private(set) var pounce = 0.0
    private(set) var tailSpread = 0.0
    private(set) var landed = -1.0
    private(set) var heart = -2.0
    private(set) var cursor: CGPoint?
    private(set) var acorn: Acorn?
    private(set) var shake: (index: Int, born: Double)?
    private(set) var ripples: [Ripple] = []
    private(set) var sprouts: [Ripple] = []
    private var lastMove = -10.0
    private var nextTrip = 0.96
    private var trips = 0
    private var willPlant = false
    private var destination: CGFloat?
    private var random: ForestRandom

    init(map: ForestMap) {
        feet = CGPoint(x: map.size.width * 0.5, y: map.ground)
        random = ForestRandom(seed: map.seed)
    }

    func head(in map: ForestMap) -> CGPoint {
        ForestPose(self, unit: map.unit).head
    }

    var isActive: Bool {
        vertical != 0 || speed != 0 || time - lastMove < 0.6 || time - landed < 0.36 || acorn != nil
            || (tailSpread > 0 && tailSpread < 1) || time - heart < 1.1
    }

    var tracking: Bool { cursor != nil && (mood == .cuddling || time - lastMove < 3.2) }

    mutating func point(at point: CGPoint?) {
        cursor = point
        lastMove = time
        if point != nil { destination = nil }
    }

    mutating func resize(from size: CGSize, to map: ForestMap) {
        let scale = map.size.width / max(size.width, 1)
        feet.x *= scale
        sprouts = sprouts.map { Ripple(point: CGPoint(x: $0.point.x * scale, y: map.ground), born: $0.born) }
        settle(in: map)
    }

    /// 密码框抢占一切互动。即使在半空中也先站稳，不能把手里的果子画在眼睛上。
    mutating func settle(in map: ForestMap) {
        feet.x = map.reachable(feet.x)
        feet.y = map.surface(at: feet.x)
        speed = 0
        vertical = 0
        pounce = 0
        tailSpread = 0
        turn = facing
        lastMove = time - 10
        cursor = nil
        gaze = .zero
        destination = nil
        acorn = nil
        shake = nil
        ripples.removeAll()
        heart = time - 2
        landed = time - 1
        rest()
    }

    mutating func tap(_ p: CGPoint, in map: ForestMap) {
        let u = map.unit
        if ForestPose(self, unit: u).contains(p) {
            rest()
            destination = nil
            heart = time
            if vertical == 0 { vertical = -5.45 * u }
            return
        }
        if let i = map.trees.lastIndex(where: { $0.contains(p) }) {
            shake = (i, time)
            let tree = map.trees[i]
            let sign: CGFloat = tree.foot.x < map.size.width / 2 ? 1 : -1
            let origin = CGPoint(x: tree.crown.x + sign * tree.radius * 0.54, y: tree.crown.y + tree.radius * 0.55)
            toss(from: origin, to: origin.x + sign * u * 0.7, in: map)
        } else if map.lake.contains(p) {
            if ripples.count >= 4 { ripples.removeFirst() }
            ripples.append(Ripple(point: p, born: time))
        } else {
            toss(from: p, to: p.x, in: map)
        }
    }

    private mutating func toss(from p: CGPoint, to x: CGFloat, in map: ForestMap) {
        let x = map.reachable(x)
        let landing = CGPoint(x: x, y: map.surface(at: x) - 0.10 * map.unit)
        let source = CGPoint(x: p.x, y: min(p.y, landing.y))
        acorn = Acorn(source: source, destination: landing, born: time)
        destination = nil
        transition(to: .watching)
    }

    private mutating func transition(to value: Mood) {
        if mood == value { return }
        mood = value
        since = time
        if value == .cuddling { heart = time }
    }

    private mutating func rest() {
        transition(to: .idle)
        nextTrip = time + random.next(0.77, 1.84)
    }

    /// 优先级：接果子 → 专心吃 / 藏 → 摸头 → 追指针 → 自己探索。指针停在远处不会永远拴住它。
    private mutating func goal(in map: ForestMap) -> CGFloat? {
        if let acorn { return acorn.destination.x }
        if mood == .eating || mood == .digging {
            guard time - since >= 1.35 else { return nil }
            if mood == .digging {
                sprouts.removeAll { abs($0.point.x - feet.x) < map.unit * 0.25 }
                if sprouts.count >= 8 { sprouts.removeFirst() }
                sprouts.append(Ripple(point: feet, born: time))
            }
            rest()
        }
        if let cursor {
            let face = head(in: map)
            if hypot(cursor.x - face.x, cursor.y - face.y) < map.unit * 0.49, vertical == 0 {
                transition(to: .cuddling)
                return nil
            }
            if time - lastMove < 3.2 {
                if abs(cursor.x - feet.x) < map.unit * 0.32 {
                    transition(to: .watching)
                    return nil
                }
                return map.reachable(cursor.x)
            }
        }
        if mood == .cuddling || mood == .watching { rest() }
        if destination == nil, time >= nextTrip {
            trips += 1
            if trips.isMultiple(of: 5) {
                transition(to: .sleeping)
                nextTrip = time + 4 + map.palette.night * 4
            } else {
                let right = feet.x < map.size.width * 0.5
                if trips.isMultiple(of: 3) {
                    let x = map.size.width * (right ? 0.63 : 0.37)
                    toss(from: CGPoint(x: x, y: map.lake.minY - map.unit), to: x, in: map)
                    return x
                }
                let offset = trips.isMultiple(of: 2) ? random.next(0.30, 0.40) : 0.22
                destination = map.size.width * (right ? 1 - offset : offset)
            }
        }
        return destination
    }

    /// 速度按身长而非屏幕像素定义。短步积分，拖窗、从后台回来时都不会跨过树桩或穿过地面。
    mutating func advance(by elapsed: Double, in map: ForestMap) {
        var left = min(0.1, elapsed)
        while left > 0 {
            let dt = min(left, 1.0 / 60)
            tick(dt, in: map)
            left -= dt
        }
    }

    private mutating func tick(_ dt: Double, in map: ForestMap) {
        time += dt
        let u = map.unit
        ripples.removeAll { time - $0.born > 1.4 }
        if let shake, time - shake.born > 1.2 { self.shake = nil }
        let target = goal(in: map)
        let distance = (target ?? feet.x) - feet.x
        // 到达要精确到目标点，不能提前几像素停在平台下方，错过正好落在边缘的果子。
        let moving = abs(distance) > 0.001
        let heading = distance < 0 ? -1.0 : 1.0
        if moving {
            transition(to: .running)
        } else if target != nil, vertical == 0 {
            destination = nil
            if let fruit = acorn {
                if time - fruit.born >= Acorn.flight, abs(feet.y - fruit.destination.y - 0.10 * u) < 2 {
                    acorn = nil
                    let plant = willPlant && feet.y == map.ground
                    transition(to: plant ? .digging : .eating)
                    willPlant = !plant
                } else {
                    transition(to: .watching)
                }
            } else if cursor != nil && time - lastMove < 3.2 {
                transition(to: .watching)
            } else { rest() }
        } else if target == nil && mood == .running { rest() }

        let direction = moving ? heading : facing
        turn += min(10 * dt, max(-10 * dt, direction - turn))
        // 手指离开或果实接住时，从当前进度收卷；中途再次抚摸也不重播第一帧。
        let playful = mood == .cuddling || time - heart < 0.93 || acorn != nil
            || (tracking && (moving || time - lastMove < 1.15))
        tailSpread = playful ? min(1, tailSpread + dt / 0.42) : max(0, tailSpread - dt / 0.64)
        let desired = moving ? heading * min(u * 4.7, sqrt(2 * 24 * u * abs(distance))) : 0
        speed += min(32 * u * dt, max(-32 * u * dt, desired - speed))
        let step = moving && speed * distance > 0 ? heading * min(abs(speed * dt), abs(distance)) : 0
        stride += abs(step) / u * 4.2
        let reach = vertical == 0 ? min(1, abs(speed) / (u * 3.9)) : 1
        pounce += (reach - pounce) * dt * (reach > pounce ? 16 : 11)
        if pounce < 0.001 { pounce = 0 }
        // 冲到台阶前蓄力，越过边缘时脚底已经抬起；走下另一侧由重力接管。
        let ahead = feet.x + heading * min(u * 0.81, abs(distance))
        if vertical == 0, map.surface(at: ahead) < feet.y - 1 { vertical = -5.55 * u }
        feet.x = map.reachable(feet.x + step)
        let floor = map.surface(at: feet.x)
        if vertical != 0 || feet.y != floor {
            vertical += u * 18 * dt
            feet.y += vertical * dt
            if vertical >= 0, feet.y >= floor {
                vertical = 0
                feet.y = floor
                landed = time
            }
        }
        let focus = acorn?.position(at: time, unit: u) ?? (tracking ? cursor : nil)
        let face = head(in: map)
        let gx = focus.map { tanh(($0.x - face.x) / u) } ?? (speed / (u * 5))
        let gy = focus.map { tanh(($0.y - face.y) / u) } ?? -0.12
        gaze.x += (gx - gaze.x) * dt * 9
        gaze.y += (gy - gaze.y) * dt * 9
    }
}
