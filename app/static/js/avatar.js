// Semprini avatar: skinned GLB with pointer-driven head look-at and IK arm pointing.
// Coordinates (three.js, Y up): character faces +Z (towards the default camera).
// The character's own left/right (bone suffix L/R) are mirrored on screen: the .R
// arm is the one drawn on the left of the canvas.
import * as THREE from 'three';
import { RoomEnvironment } from 'three/addons/environments/RoomEnvironment.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { CCDIKSolver } from 'three/addons/animation/CCDIKSolver.js';

const container = document.querySelector( '.canvas-container' );
const MODEL_URL = container.dataset.model;
const HOTZONE = container.closest( '.about' ) || container;
// Blog post titles: the main entry list and the sidebar recent/popular lists.
const LINK_SELECTOR = 'h2.post_title a, .post-summary h5 a';

const MAX_VIEW_WIDTH = 320;
const VIEW_ASPECT = 320 / 450;   // portrait: the whole standing figure, wide enough for an extended arm
const HEADER_RESERVE = 138;      // in-flow height the header keeps; the rest overhangs the page
const MAX_PIXEL_RATIO = 2;       // a 320px figure gains nothing from a 3x drawing buffer
const HEAD_MAX_ANGLE = THREE.MathUtils.degToRad( 38 );
const HEAD_SMOOTH = 6;      // 1/s, larger = snappier
const HEAD_SWITCH_MS = 1400;
const ARM_SMOOTH = 4;
const ARM_REACH = 0.74;     // < upper arm + forearm so the elbow stays bent
const LOOK_PLANE_Z = 1.6;   // plane in front of the face that pointer rays hit
const IDLE_AFTER_MS = 4000;
const REST_FPS = 20;        // frame rate while nothing is going on: see resting()
const WAKE_MS = 1500;       // full frame rate for this long after anything changes
// The model stands from y = +1.0 (crown) to -2.17 (soles). The distance fits
// the lot with a little room to spare: the toes stand ~0.6 proud of the target
// plane, so perspective magnifies them and a tighter framing clips the feet.
const CAM_TARGET = new THREE.Vector3( - 0.1, - 0.65, 0 );
const CAM_DIST = 4.7;
// Narration companion. On a narrated page the avatar leaves the header and
// stands beside the section being read, walking down the page as the narration
// moves between sections; audioblog.js drives it through pinTo()/unpin().
const PIN_SCALE = 0.8;      // a fifth smaller: it stands beside the text, not over the page
const PIN_OVERLAP = 0.3;    // fraction of its width that laps over the content's right edge
const PIN_SMOOTH = 4;       // 1/s, how fast it walks from one section to the next
const PIN_MARGIN = 12;      // keeps it this far inside the viewport
const PIN_MIN_WIDTH = 720;  // narrower than this the text fills the screen: stay in the header
const REDUCED_MOTION = window.matchMedia( '(prefers-reduced-motion: reduce)' ).matches;
// Presenting. While narration plays the avatar works like a presenter: it looks
// between the section being read and the camera the way a speaker looks between
// their slides and the room, points out each new section as it arrives, and
// talks with its hands in between. A pointer coming close interrupts all of it
// for a few seconds, then it picks the presentation back up.
// Still to come: mouth shapes off the narration audio, and walking between marks.
const PRESENT_NEAR = 90;                       // px around the canvas that counts as "close"
const PRESENT_ATTENTION_MS = [ 2200, 6000 ];   // how long the pointer holds its attention
const PRESENT_COOLDOWN_MS = 4000;              // ... and how long before it can take it again
const GAZE_TEXT_MS = [ 1600, 3400 ];           // a glance at the section being read
const GAZE_CAMERA_MS = [ 1500, 3000 ];         // ... and back to the room
const POINT_HOLD_MS = [ 1200, 1900 ];          // "here is the next bit"
const GESTURE_MS = [ 1400, 2800 ];
const GESTURE_DRIFT = 0.06;                    // a held hand is never quite still

// Where each hand goes, in model space: +X is the character's left, which is
// screen right; +Z is towards the viewer; the shoulders sit at y -0.71, z 0.16
// and the arms reach 0.74. null rests that arm. The .R arm is the one drawn on
// the left, nearest the text, so it does the pointing and .L mostly beats along.
// The view is only as wide as the body, so a hand much past x -0.95 / +0.75 at
// this depth leaves the frame - these all sit inside that.
// `palm` is the way the pads face and `fingers` the way the paw points; without
// `fingers` it carries on along the forearm. An open palm is what makes a gesture
// read as friendly, so talking hands turn up and out, never flat down. A palm
// that faces the reader also costs the forearm least roll: straight up is near the limit.
const GESTURES = [
	{   // both hands, talking: open to the reader, as if holding the idea out
		weight: 3,
		L: { at: [ 0.26, - 1.00, 0.88 ], palm: [ 0.10, 0.25, 0.95 ], fingers: [ 0.40, 0.90, 0.30 ] },
		R: { at: [ - 0.46, - 1.00, 0.88 ], palm: [ - 0.10, 0.25, 0.95 ], fingers: [ - 0.40, 0.90, 0.30 ] },
	},
	{   // open hand towards the text
		weight: 2, L: null,
		R: { at: [ - 0.86, - 0.98, 0.76 ], palm: [ 0.10, 0.25, 0.95 ] },
	},
	{   // one hand up, making a point
		weight: 2, R: null,
		L: { at: [ 0.62, - 0.74, 0.80 ], palm: [ - 0.45, 0.10, 0.90 ], fingers: [ 0.15, 1, 0.20 ] },
	},
	{   // the near hand, raised
		weight: 2, L: null,
		R: { at: [ - 0.84, - 0.70, 0.78 ], palm: [ 0.35, 0.35, 0.87 ], fingers: [ - 0.55, 0.80, 0.20 ] },
	},
	{ weight: 1, L: null, R: null },                                         // hands down for a beat
];
const SHOW_PALM = [ 0, 0.20, 0.98 ];           // pointing at the text or a title: "here it is"
const INVITE = { palm: [ 0, 0.40, 0.90 ], fingers: [ 0.45, 0.80, 0.35 ] };    // the free hand, to the reader (.L; mirrored for .R)
const INVITE_Y = - 1.6;                        // ... held low, clear of the muzzle
const GREET_PALM = [ 0, 0.10, 1 ];             // following the cursor: pads to the glass
const WRIST_BEND = THREE.MathUtils.degToRad( 58 );   // most the paw leaves the line of the forearm
// Turning a palm over is shared along the arm, so no one joint wrings the skin: a little
// from the shoulder, near half of the rest in the forearm, what is left at the wrist.
const SHOULDER_ROLL = 0.12;
const FOREARM_ROLL = 0.45;
const MAX_ROLL = THREE.MathUtils.degToRad( 100 );    // past this the palm just does not come all the way

// What is being pointed at can be anywhere on the page, and reaching straight for
// it would throw the paw out of frame. The arm goes no further than the edge of
// what the camera sees, and the paw itself points the rest of the way.
const POINT_LIMIT = { L: 0.9, R: - 1.1, yLo: - 1.6, yHi: 0.05 };

let camera, scene, renderer;
let skinned, ikSolver;
let head, headRestQuat;
let torso, torsoRestQuat, torsoRestPos;
const arms = {};            // side -> { ik, upper, hand, restTarget, target, active }
const face = {};            // lids, brows, ears, mouth bones + rest transforms
const lidRest = {};
const tmpQ = new THREE.Quaternion();
const tmpQ2 = new THREE.Quaternion();
const tmpQ3 = new THREE.Quaternion();
const parentQ = new THREE.Quaternion();
const parentQInv = new THREE.Quaternion();
const tmpV = new THREE.Vector3();
const tmpV2 = new THREE.Vector3();
const tmpE = new THREE.Euler();
const lookPlane = new THREE.Plane( new THREE.Vector3( 0, 0, -1 ), LOOK_PLANE_Z );
const raycaster = new THREE.Raycaster();
const pointerNDC = new THREE.Vector2( 0, 0 );
const lookPoint = new THREE.Vector3( 0, -0.2, LOOK_PLANE_Z );  // where the head looks
const lookGoal = new THREE.Vector3().copy( lookPoint );
const cursorPoint = new THREE.Vector3().copy( lookPoint );
const linkPoint = new THREE.Vector3();
let hoverLink = null;
let lookAtCamera = false;
let headSwitchAt = 0;
let pointerInHotzone = false;
let lastPointerTime = 0;
let idleNextChange = 0;
let needsRender = true;
let elapsed = 0;
let pin = null;             // { el, content, avoid } while narration owns where it stands
// Presenter state. `on` is narration playing; presenting() also needs the pin,
// since the behaviour only makes sense standing beside the text it is reading.
const present = {
	on: false,
	gazeCamera: false,
	gazeUntil: 0,
	gesture: GESTURES[ 0 ],
	gestureUntil: 0,
	pointing: false,        // showing where the new section starts
	attentionUntil: 0,      // the pointer came close and took over until here
};
const gazePoint = new THREE.Vector3();
const handPoint = { L: new THREE.Vector3(), R: new THREE.Vector3() };
let pinY = 0;               // eased top of the canvas, in document space
let viewH = 0;              // rendered canvas height, in CSS pixels
const timer = new THREE.Timer();
let lastFrameAt = 0;
let awakeUntil = 0;         // full frame rate until then: see resting()
let armsMoving = false;
let layoutQueued = false;
// Geometry, so a frame never reads the DOM after writing to it: see
// measureSection(). The canvas box is tracked rather than read back.
const viewport = { w: window.innerWidth, h: window.innerHeight };
const canvasBox = { left: 0, top: 0, width: 0, height: 0 };
const geo = { section: null, bar: null, scrollY: 0, linkVisible: false };

// --- expression state. Every value is a 0..1 (or signed) intent that the
// face update eases towards, so later features can set them directly.
const LID_HIDE = 0.02;      // a lid less closed than this is not drawn: even flat it leaves a sliver by the brow
const LID_LEAN = 0.3;       // radians a barely lowered lid tips forward, to clear the bulge of the eye
const BREATH_PERIOD = 4.2;
const expr = {
	blink: { L: 0, R: 0 },          // 0 open .. 1 closed (target)
	blinkNow: { L: 0, R: 0 },       // eased
	narrow: 0,                      // squint: partial lid + brows down
	narrowNow: 0,
	browRaise: 0,                   // -1 furrow .. +1 raise
	browRaiseNow: 0,
	ear: { L: { flick: 0, tilt: 0 }, R: { flick: 0, tilt: 0 } },       // target, radians
	earNow: { L: { flick: 0, tilt: 0 }, R: { flick: 0, tilt: 0 } },
	mouthOpen: 0, mouthWide: 0,     // speech: 0..1 each
	mouthOpenNow: 0, mouthWideNow: 0,
};
// Ear expression offsets are bone-local XYZ eulers (radians), matching the Blender
// pose tests: X ~ flick forward/back, Z ~ side tilt.
let nextBlinkAt = 2.0;
let blinkPhase = { L: 0, R: 0 };   // >0 while a blink is in flight (seconds)
let nextEarEventAt = 3.0;
let earEvent = null;               // { side, kind, t0, dur }
let speechAmp = 0;                 // driven by speak(); 0 = silent

init();

// Public hooks. audioblog.js owns where the avatar stands while a page is being
// read aloud; the rest of its behaviour stays pointer-driven.
window.sempriniAvatar = { pinTo, unpin, setPresenting, speak, setExpression };

function init() {

	renderer = new THREE.WebGLRenderer( { antialias: true, alpha: true, stencil: true } );
	renderer.toneMapping = THREE.ACESFilmicToneMapping;
	container.appendChild( renderer.domElement );

	camera = new THREE.PerspectiveCamera( 45, VIEW_ASPECT, 0.25, 20 );
	camera.position.set( CAM_TARGET.x + 0.3, CAM_TARGET.y, CAM_DIST );
	camera.lookAt( CAM_TARGET );
	layout();

	const pmremGenerator = new THREE.PMREMGenerator( renderer );
	scene = new THREE.Scene();
	const room = new RoomEnvironment();
	scene.environment = pmremGenerator.fromScene( room, 0.04 ).texture;
	// Only the baked texture is kept; the generator and the room are one-offs.
	room.dispose();
	pmremGenerator.dispose();

	new GLTFLoader().load( MODEL_URL, onModelLoaded );

	window.addEventListener( 'pointermove', onPointerMove, { passive: true } );
	// Resize fires far faster than frames; animate() lays out once per frame.
	window.addEventListener( 'resize', () => { layoutQueued = true; wake(); } );
	// Beside the text, scrolling carries it along and needs every frame.
	window.addEventListener( 'scroll', () => { if ( pin ) wake(); }, { passive: true } );
	window.addEventListener( 'blur', () => { pointerInHotzone = false; hoverLink = null; } );
	document.addEventListener( 'pointerleave', () => { pointerInHotzone = false; hoverLink = null; } );
	document.addEventListener( 'pointerover', onPointerOver, { passive: true } );

	renderer.setAnimationLoop( animate );

}

// True while the avatar is standing beside the narration rather than in the
// header. Checked rather than cached, so widening a narrow window puts it back
// beside the text without waiting for the next section.
function pinned() {

	return pin !== null && viewport.w >= PIN_MIN_WIDTH;

}

// The canvas is fixed to the top of the viewport so the avatar stays put while the
// page scrolls; the container keeps its place in the header layout.
function layout() {

	viewport.w = window.innerWidth;
	viewport.h = window.innerHeight;
	const slot = Math.round( Math.min( MAX_VIEW_WIDTH, Math.max( 180, viewport.w * 0.42 ) ) );
	const slotH = Math.round( slot / VIEW_ASPECT );
	// The header keeps its slot whatever the avatar is doing, so narration
	// starting does not reflow the page underneath it.
	container.style.width = `${ slot }px`;
	container.style.height = `${ slotH }px`;
	container.style.marginBottom = `${ Math.min( 0, HEADER_RESERVE - slotH ) }px`;

	const w = pinned() ? Math.round( slot * PIN_SCALE ) : slot;
	viewH = Math.round( w / VIEW_ASPECT );
	// Both of these reallocate the drawing buffer, and this runs on every
	// section change as well as on resize, so only when something changed.
	const ratio = Math.min( window.devicePixelRatio, MAX_PIXEL_RATIO );
	if ( ratio !== renderer.getPixelRatio() ) renderer.setPixelRatio( ratio );
	if ( w !== canvasBox.width || viewH !== canvasBox.height ) {

		renderer.setSize( w, viewH );
		camera.aspect = w / viewH;
		camera.updateProjectionMatrix();
		canvasBox.width = w;
		canvasBox.height = viewH;

	}

	const canvas = renderer.domElement;
	if ( pinned() ) {

		const right = ( pin.content || pin.el ).getBoundingClientRect().right;
		const x = Math.min( viewport.w - w - PIN_MARGIN, right - w * PIN_OVERLAP );
		canvasBox.left = Math.round( Math.max( PIN_MARGIN, x ) );

	} else {

		canvasBox.left = Math.round( container.getBoundingClientRect().left );
		canvasBox.top = 0;
		canvas.style.top = '0px';

	}
	canvas.style.left = `${ canvasBox.left }px`;
	// The section's first line may have moved; sectionPoint measures it again.
	if ( pin ) pin.start = null;
	needsRender = true;
	wake();

}

// Vertical placement while pinned. The goal is in document space, so scrolling
// carries the avatar with its section immediately and only a change of section
// is eased - easing the viewport position instead would leave it lagging behind
// every scroll.
function placePin( dt, snap = false ) {

	if ( ! pinned() || ! geo.section ) return;

	const rect = geo.section;
	const goal = rect.top + geo.scrollY + rect.height / 2 - viewH / 2;
	pinY = ( snap || REDUCED_MOTION ) ? goal : ease( pinY, goal, PIN_SMOOTH, dt );

	// The player bar is sticky at the top of the page: stand under it, not across it.
	let floor = PIN_MARGIN;
	const bar = geo.bar;
	if ( bar && bar.top <= PIN_MARGIN && bar.bottom > 0 ) floor = bar.bottom + PIN_MARGIN;

	const top = Math.round( Math.min( viewport.h - viewH - PIN_MARGIN, Math.max( floor, pinY - geo.scrollY ) ) );
	if ( top !== canvasBox.top ) {

		canvasBox.top = top;
		renderer.domElement.style.top = `${ top }px`;

	}

}

// Stand beside `el` instead of in the header: `content` is the column whose
// right edge the avatar laps over, `avoid` a sticky bar to stay clear of.
function pinTo( el, { content = null, avoid = null } = {} ) {

	if ( ! el ) { unpin(); return; }
	const arriving = ! pinned();      // coming from the header: appear in place, don't glide down
	const changed = ! pin || pin.el !== el;
	pin = { el, content, avoid };
	layout();
	measureSection();
	placePin( 0, arriving );
	if ( changed && present.on ) newSection();

}

function unpin() {

	if ( ! pin ) return;
	pin = null;
	present.on = false;
	layout();

}

// Narration playing or paused. A paused presenter holds still: it keeps its
// place beside the text, but it has stopped talking, so it stops gesturing.
function setPresenting( on ) {

	if ( on === present.on ) return;
	present.on = !! on;
	if ( present.on ) newSection();

}

function presenting() {

	return present.on && pinned() && !! skinned;

}

// Nothing needs every frame: no narration, no pointer about, no hovered title,
// no arm still settling and nothing changed a moment ago. Breathing and
// blinking are all that is left, and they read fine at REST_FPS.
function resting( now ) {

	return ! presenting() && ! hoverLink && ! pointerInHotzone && ! armsMoving
		&& now - lastPointerTime > IDLE_AFTER_MS && now > awakeUntil;

}

function wake() {

	awakeUntil = performance.now() + WAKE_MS;

}

function rand( range ) {

	return range[ 0 ] + Math.random() * ( range[ 1 ] - range[ 0 ] );

}

// A new section is a beat in the talk: look at it, point out where it starts,
// and only then carry on talking with the hands.
function newSection() {

	const now = performance.now();
	present.pointing = true;
	present.gestureUntil = now + rand( POINT_HOLD_MS );
	present.gazeCamera = false;
	present.gazeUntil = now + rand( GAZE_TEXT_MS );

}

function nextGesture( now ) {

	present.pointing = false;
	const total = GESTURES.reduce( ( sum, g ) => sum + g.weight, 0 );
	const draw = () => {

		let r = Math.random() * total;
		for ( const g of GESTURES ) { r -= g.weight; if ( r <= 0 ) return g; }
		return GESTURES[ 0 ];

	};
	let g = draw();
	if ( g === present.gesture ) g = draw();   // one retry, so it rarely repeats itself
	present.gesture = g;
	present.gestureUntil = now + rand( GESTURE_MS );

}

// Screen point on the section being read, as a world point on the look plane.
// `start` aims at the first line, which is what gets pointed at; otherwise it is
// the middle of however much of the section is actually on screen, which is
// where a presenter's eyes would go.
const sectionRange = document.createRange();
function sectionPoint( out, start ) {

	const box = geo.section;
	if ( ! box ) return null;
	if ( start ) {

		pin.start = pin.start || firstLine( pin.el, box );
		return screenToWorld( box.left + pin.start.x, box.top + pin.start.y, out );

	}
	const top = Math.max( box.top, 0 );
	const bottom = Math.min( box.bottom, viewport.h );
	return screenToWorld( box.left + box.width * 0.55, ( top + bottom ) / 2, out );

}

// Where a section's first line starts, as an offset from the section's box, so
// it is measured once per section rather than every frame - a range over the
// whole section returns a box for every line and element in it. Sections open
// with their permalink anchor, invisible until hovered, and headings with an
// alias: point past both at the content.
function firstLine( el, box ) {

	const content = [ ...el.children ].find( ( c ) => ! c.matches( '.cue-section__anchor, .cue-section__alias' ) );
	let r = null;
	if ( content ) {

		sectionRange.selectNodeContents( content );
		r = [ ...sectionRange.getClientRects() ].find( ( rect ) => rect.width && rect.height );

	}
	r = r || box;
	return { x: r.left - box.left + Math.min( 40, r.width / 2 ), y: r.top - box.top + r.height / 2 };

}

// Every DOM read a frame needs, taken before placePin() writes the canvas
// position: reading after that write forces a synchronous layout, and this
// runs every frame. The canvas box is never read back - only this code moves it.
function measureSection() {

	const on = pinned() && pin.el.isConnected;
	geo.section = on ? pin.el.getBoundingClientRect() : null;
	geo.bar = on && pin.avoid ? pin.avoid.getBoundingClientRect() : null;
	geo.scrollY = window.scrollY;

}

function measure() {

	measureSection();
	if ( geo.section && present.pointing && ! pin.start ) pin.start = firstLine( pin.el, geo.section );
	geo.linkVisible = skinned ? updateLinkPoint() : false;

}

// Presenter gaze: between the section and the room, unless the pointer has just
// come close, in which case it has the avatar's attention for a few seconds.
function presentLook( now ) {

	if ( now < present.attentionUntil ) { lookGoal.copy( cursorPoint ); return; }

	if ( now >= present.gazeUntil ) {

		present.gazeCamera = ! present.gazeCamera;
		present.gazeUntil = now + rand( present.gazeCamera ? GAZE_CAMERA_MS : GAZE_TEXT_MS );

	}
	if ( ! present.gazeCamera && sectionPoint( gazePoint, false ) ) lookGoal.copy( gazePoint );
	else lookGoal.copy( camera.position );

}

// What an arm is asked to do: a point to reach for, the way the pads face and,
// optionally, the way the paw points. One per side, reused every frame.
class Aim {

	constructor() {

		this.point = new THREE.Vector3();
		this.palm = new THREE.Vector3();
		this.fingers = new THREE.Vector3();
		this.bent = false;      // does `fingers` apply?

	}

	set( point, palm, fingers = null ) {

		this.point.copy( point );
		this.palm.fromArray( palm ).normalize();
		this.bent = fingers !== null;
		if ( fingers ) this.fingers.fromArray( fingers ).normalize();
		return this;

	}

}
const aim = { L: new Aim(), R: new Aim() };

// Reach for a point as far as the frame allows, with the paw turned towards where it
// really is. `lift` leans the fingers upwards, for a wave rather than a point.
const pointFingers = [ 0, 0, 0 ];
function pointTo( side, at, palm, lift, yHi = Infinity ) {

	arms[ side ].upper.getWorldPosition( tmpV );
	tmpV2.subVectors( at, tmpV ).normalize();
	pointFingers[ 0 ] = tmpV2.x;
	pointFingers[ 1 ] = lift ? Math.max( tmpV2.y, 0 ) + lift : tmpV2.y;
	pointFingers[ 2 ] = 0.2;
	tmpV.copy( at );
	tmpV.x = side === 'L' ? Math.min( at.x, POINT_LIMIT.L ) : Math.max( at.x, POINT_LIMIT.R );
	tmpV.y = Math.min( Math.max( at.y, POINT_LIMIT.yLo ), yHi );
	return aim[ side ].set( tmpV, palm, pointFingers );

}

// The arm on the cursor's side goes to meet it, pads to the glass and fingers up.
function greet( out ) {

	const side = lookPoint.x >= 0 ? 'L' : 'R';
	out[ side ] = pointTo( side, lookPoint, GREET_PALM, 0.5 );

}

// Presenter hands. Gesture targets are authored positions rather than
// directions: updateArms aims the arm at the point and extends it to its own
// reach, so a position roughly a reach away lands where it was drawn.
function presentArms( now, out ) {

	// The pointer took over: the nearer arm follows it, as it does in the header.
	if ( now < present.attentionUntil ) {

		greet( out );
		return;

	}

	if ( now >= present.gestureUntil ) nextGesture( now );

	// Pointing out where the section starts, while it is still on screen to point at.
	if ( present.pointing ) {

		if ( sectionPoint( handPoint.R, true ) ) {

			out.R = pointTo( 'R', handPoint.R, SHOW_PALM, 0, POINT_LIMIT.yHi );
			return;

		}
		nextGesture( now );

	}

	const drift = GESTURE_DRIFT * Math.sin( elapsed * 2 * Math.PI / 1.7 );
	const drift2 = GESTURE_DRIFT * Math.sin( elapsed * 2 * Math.PI / 2.3 );
	for ( const side of [ 'L', 'R' ] ) {

		const hand = present.gesture[ side ];
		if ( ! hand ) continue;
		const { at, palm, fingers } = hand;
		const wobble = side === 'L' ? drift : drift2;
		handPoint[ side ].set( at[ 0 ], at[ 1 ] + wobble, at[ 2 ] + wobble * 0.5 );
		out[ side ] = aim[ side ].set( handPoint[ side ], palm, fingers );

	}

}

function onModelLoaded( gltf ) {

	scene.add( gltf.scene );
	// One primitive per material; all share the same skeleton.
	const skinnedMeshes = [];
	gltf.scene.traverse( ( o ) => { if ( o.isSkinnedMesh ) skinnedMeshes.push( o ); } );
	if ( skinnedMeshes.length === 0 ) { needsRender = true; return; }
	skinned = skinnedMeshes[ 0 ];

	// Skinned meshes are frustum-culled by their rest-pose bounds; disable so posed arms never vanish.
	for ( const m of skinnedMeshes ) m.frustumCulled = false;
	setupMouthPortal( skinnedMeshes );

	// GLTFLoader sanitises node names: Blender's "Hand.L" arrives as "HandL".
	const bones = skinned.skeleton.bones;
	const index = ( name ) => bones.findIndex( ( b ) => b.name === name );
	const bone = ( name ) => bones[ index( name ) ];

	head = bone( 'Head' );
	headRestQuat = head.quaternion.clone();
	torso = bone( 'Torso' );
	torsoRestQuat = torso.quaternion.clone();
	torsoRestPos = torso.position.clone();

	// Face bones: Brow and Mouth were authored pointing straight down, so their local +Y
	// is world down. Lid runs down the slope of the eye; scale.y draws the lid along it.
	for ( const side of [ 'L', 'R' ] ) {

		const lid = bone( `Lid${ side }` );
		const brow = bone( `Brow${ side }` );
		const ear = bone( `Ear${ side }` );
		face[ side ] = {
			lid, brow, ear,
			browRestPos: brow.position.clone(),
			earRestQuat: ear.quaternion.clone(),
		};
		lidRest[ side ] = lid.quaternion.clone();
		setLid( side, 0 );

	}

	face.mouth = bone( 'Mouth' );
	face.mouth.scale.set( 0.4, 0.05, 1 );

	const iks = [];
	for ( const side of [ 'L', 'R' ] ) {

		const ikBone = bone( `IK_Hand${ side }` );
		const hand = bone( `Hand${ side }` );
		const upper = bone( `UpperArm${ side }` );
		const fore = bone( `ForeArm${ side }` );
		const restTarget = hand.getWorldPosition( new THREE.Vector3() );
		// The paw at rest: the bone's +Y runs along the fingers, the thumb is on the
		// body's side and the pads face down and back.
		const handQuat = hand.getWorldQuaternion( new THREE.Quaternion() );
		const fingers = new THREE.Vector3( 0, 1, 0 ).applyQuaternion( handQuat );
		const palmRest = new THREE.Vector3( side === 'L' ? - 1 : 1, 0, 0 ).cross( fingers ).normalize();
		if ( palmRest.y > 0 ) palmRest.negate();
		const ik = {
			target: index( `IK_Hand${ side }` ),
			effector: index( `Hand${ side }` ),
			links: [ { index: index( `ForeArm${ side }` ) }, { index: index( `UpperArm${ side }` ) } ],
			iteration: 20,
			minAngle: 0.0,
			maxAngle: 0.5,
		};
		// Normalised: the file's are rounded, and angleTo() between a rounded pair never
		// gets near zero, which kept a resting arm "moving" for ever.
		const restPose = [ upper, fore, hand ].map( ( b ) => [ b, b.quaternion.clone().normalize() ] );
		arms[ side ] = {
			ik: ikBone,
			chain: ik,
			upper,
			fore, hand, restPose, handRest: restPose[ 2 ][ 1 ],
			palmRest: palmRest.applyQuaternion( handQuat.invert() ),      // in the bone's own axes
			palm: new THREE.Vector3(), fingers: new THREE.Vector3(),
			roll: 0, rollGoal: 0,       // turn of the paw about the forearm, now and wanted
			bend: 0,                    // 0 = paw in line with the forearm .. 1 = towards `fingers`
			restTarget,
			target: restTarget.clone(),
			goal: restTarget.clone(),
			solve: false,               // does it need IK this frame?
			homing: true,               // on its way back to rest, or there
		};
		iks.push( ik );

	}

	ikSolver = new CCDIKSolver( skinned, iks );
	window.__avatarDebug = {
		arms, head, ikSolver, lookPoint, linkPoint, cursorPoint, camera, scene, renderer, face, expr,
		get inHot() { return pointerInHotzone; },
		get link() { return hoverLink; },
		get lookAtCamera() { return lookAtCamera; },
		present, GESTURES,
		speak, setExpression, pinTo, unpin, setPresenting,
	};
	needsRender = true;

}

// Public hooks for later features (speech, moods). Values are eased in updateFace.
function setExpression( partial ) {

	Object.assign( expr, partial );

}

// Drive the mouth from an amplitude in 0..1 (e.g. from audio analysis); 0 closes it.
function speak( amplitude ) {

	speechAmp = Math.max( 0, Math.min( 1, amplitude ) );

}

// The mouth is a stencil portal: the mask ellipse (scaled by the Mouth bone) is
// drawn invisibly after the body, writing stencil=1 only where it is the nearest
// surface. The cavity then draws through that stencil ignoring the muzzle's
// depth, so the bowl appears recessed into the head; tongue and teeth depth-test
// against the cavity. Anything really in front of the mouth (a paw) still
// occludes it because the mask failed the depth test there.
function setupMouthPortal( meshes ) {

	const byMat = {};
	for ( const m of meshes ) byMat[ m.material.name ] = m;
	const mask = byMat.mouth_mask, cavity = byMat.mouth_cavity;
	if ( ! mask || ! cavity ) return;

	mask.renderOrder = 10;
	Object.assign( mask.material, {
		colorWrite: false, depthWrite: false, side: THREE.DoubleSide,
		stencilWrite: true, stencilRef: 1, stencilFunc: THREE.AlwaysStencilFunc,
		stencilZPass: THREE.ReplaceStencilOp, stencilZFail: THREE.KeepStencilOp, stencilFail: THREE.KeepStencilOp,
	} );

	cavity.renderOrder = 11;
	Object.assign( cavity.material, {
		side: THREE.DoubleSide, depthFunc: THREE.AlwaysDepth, depthWrite: true,
		stencilWrite: true, stencilRef: 1, stencilFunc: THREE.EqualStencilFunc,
		stencilZPass: THREE.KeepStencilOp, stencilZFail: THREE.KeepStencilOp, stencilFail: THREE.KeepStencilOp,
		envMapIntensity: 0.25,
	} );

	for ( const name of [ 'mouth_tongue', 'mouth_teeth' ] ) {

		const part = byMat[ name ];
		if ( ! part ) continue;
		part.renderOrder = 12;
		Object.assign( part.material, {
			stencilWrite: true, stencilRef: 1, stencilFunc: THREE.EqualStencilFunc,
			stencilZPass: THREE.KeepStencilOp, stencilZFail: THREE.KeepStencilOp, stencilFail: THREE.KeepStencilOp,
			envMapIntensity: 0.5,
		} );

	}

	for ( const m of Object.values( byMat ) ) m.material.needsUpdate = true;

}

function screenToWorld( clientX, clientY, out ) {

	const rect = canvasBox;
	pointerNDC.set(
		( ( clientX - rect.left ) / rect.width ) * 2 - 1,
		- ( ( clientY - rect.top ) / rect.height ) * 2 + 1
	);
	raycaster.setFromCamera( pointerNDC, camera );
	return raycaster.ray.intersectPlane( lookPlane, out ) ? out : null;

}

function onPointerMove( ev ) {

	const c = canvasBox;
	const rect = { left: c.left, top: c.top, right: c.left + c.width, bottom: c.top + c.height };
	const hz = HOTZONE.getBoundingClientRect();
	const inside = ( r ) => ev.clientX >= r.left && ev.clientX <= r.right && ev.clientY >= r.top && ev.clientY <= r.bottom;
	pointerInHotzone = inside( hz ) || inside( rect );
	lastPointerTime = performance.now();

	// Mid-presentation, a pointer coming close to the avatar takes its attention
	// for a few seconds. The cooldown is what makes it go back to the talk even
	// if the reader keeps the pointer there.
	if ( presenting() ) {

		const near = ev.clientX >= rect.left - PRESENT_NEAR && ev.clientX <= rect.right + PRESENT_NEAR
			&& ev.clientY >= rect.top - PRESENT_NEAR && ev.clientY <= rect.bottom + PRESENT_NEAR;
		if ( near && lastPointerTime >= present.attentionUntil + PRESENT_COOLDOWN_MS ) {

			present.attentionUntil = lastPointerTime + rand( PRESENT_ATTENTION_MS );

		}

	}

	screenToWorld( ev.clientX, ev.clientY, cursorPoint );

}

function onPointerOver( ev ) {

	const link = ev.target.closest ? ev.target.closest( LINK_SELECTOR ) : null;
	if ( link === hoverLink ) return;
	hoverLink = link;
	// Start on the cursor so the glance towards the camera reads as a second beat
	lookAtCamera = false;
	headSwitchAt = performance.now() + HEAD_SWITCH_MS;

}

// Aim at the start of the title text itself: the anchor's box can be far wider
// than its glyphs (centred headings), so measure the text range's first line.
const linkRange = document.createRange();
function updateLinkPoint() {

	if ( ! hoverLink || ! hoverLink.isConnected ) { hoverLink = null; return false; }
	linkRange.selectNodeContents( hoverLink );
	const rects = linkRange.getClientRects();
	const r = rects.length ? rects[ 0 ] : hoverLink.getBoundingClientRect();
	return screenToWorld( r.left + Math.min( 40, r.width / 2 ), r.top + r.height / 2, linkPoint ) !== null;

}

function updateLookTargets( now ) {

	if ( presenting() ) { presentLook( now ); return; }

	if ( hoverLink ) {

		if ( now >= headSwitchAt ) {

			lookAtCamera = ! lookAtCamera;
			headSwitchAt = now + HEAD_SWITCH_MS;

		}

		lookGoal.copy( lookAtCamera ? camera.position : cursorPoint );
		return;

	}

	// A pointer resting in the hotzone keeps the avatar's attention
	if ( pointerInHotzone || now - lastPointerTime < IDLE_AFTER_MS ) {

		lookGoal.copy( cursorPoint );
		return;

	}

	if ( now < idleNextChange ) return;
	idleNextChange = now + 2500 + Math.random() * 3500;
	// glance around, mostly ahead
	lookGoal.set( ( Math.random() - 0.5 ) * 2.4, - 0.3 + ( Math.random() - 0.3 ) * 1.4, LOOK_PLANE_Z );

}

function ease( current, target, rate, dt ) {

	return current + ( target - current ) * ( 1 - Math.exp( - rate * dt ) );

}

// Breathing: a slow torso rise/expand with the head bobbing in counter-phase.
// Returns the current breath phase in -1..1 so other parts can ride on it.
function updateBreath() {

	const phase = Math.sin( elapsed * 2 * Math.PI / BREATH_PERIOD );
	const inhale = ( phase + 1 ) / 2;   // 0..1
	torso.position.copy( torsoRestPos );
	torso.position.y += 0.012 * inhale;
	torso.scale.set( 1 + 0.012 * inhale, 1 + 0.008 * inhale, 1 + 0.015 * inhale );
	// tiny forward/back lean so the head gets a visible cadence
	tmpE.set( 0.018 * phase, 0, 0.004 * Math.sin( elapsed * 2 * Math.PI / ( BREATH_PERIOD * 1.9 ) ) );
	torso.quaternion.copy( torsoRestQuat ).multiply( tmpQ3.setFromEuler( tmpE ) );
	return phase;

}

function scheduleBlink() {

	nextBlinkAt = elapsed + 2.2 + Math.random() * 4.5;

}

function updateBlink( dt ) {

	if ( elapsed >= nextBlinkAt ) {

		scheduleBlink();
		const wink = Math.random() < 0.12;
		const side = Math.random() < 0.5 ? 'L' : 'R';
		for ( const s of [ 'L', 'R' ] ) if ( ! wink || s === side ) blinkPhase[ s ] = 1e-6;
		// occasional double blink
		if ( ! wink && Math.random() < 0.25 ) nextBlinkAt = elapsed + 0.35;

	}

	for ( const s of [ 'L', 'R' ] ) {

		let target = expr.blink[ s ];
		if ( blinkPhase[ s ] > 0 ) {

			blinkPhase[ s ] += dt;
			const dur = 0.24;
			const t = blinkPhase[ s ] / dur;
			if ( t >= 1 ) blinkPhase[ s ] = 0;
			else target = Math.max( target, Math.sin( Math.PI * Math.min( 1, t ) ) );

		}

		// closing is fast, opening a touch slower
		const rate = target > expr.blinkNow[ s ] ? 40 : 18;
		expr.blinkNow[ s ] = ease( expr.blinkNow[ s ], target, rate, dt );

	}

}

function scheduleEarEvent() {

	nextEarEventAt = elapsed + 3 + Math.random() * 7;

}

function updateEars( dt ) {

	// spontaneous flicks / droops while resting
	if ( ! earEvent && elapsed >= nextEarEventAt ) {

		scheduleEarEvent();
		const side = Math.random() < 0.5 ? 'L' : 'R';
		const kind = Math.random() < 0.65 ? 'flick' : 'droop';
		earEvent = { side, kind, t0: elapsed, dur: kind === 'flick' ? 0.42 : 2.4 };

	}

	for ( const s of [ 'L', 'R' ] ) {

		let flick = expr.ear[ s ].flick;
		let tilt = expr.ear[ s ].tilt;

		if ( earEvent && earEvent.side === s ) {

			const t = ( elapsed - earEvent.t0 ) / earEvent.dur;
			if ( t >= 1 ) earEvent = null;
			else if ( earEvent.kind === 'flick' ) flick += ( s === 'L' ? - 0.7 : 0.45 ) * Math.sin( Math.PI * t );
			else tilt += ( s === 'L' ? - 0.25 : 0.4 ) * Math.sin( Math.PI * t );   // droop / sag outwards

		}

		const now = expr.earNow[ s ];
		const rate = earEvent && earEvent.side === s && earEvent.kind === 'flick' ? 60 : 8;
		now.flick = ease( now.flick, flick, rate, dt );
		now.tilt = ease( now.tilt, tilt, rate, dt );

		// bone-local flick/tilt on top of the rest pose (as in the Blender pose tests)
		const f = face[ s ];
		tmpE.set( now.flick, 0, now.tilt );
		f.ear.quaternion.copy( f.earRestQuat ).multiply( tmpQ.setFromEuler( tmpE ) );

	}

}

// The lid is modelled shut; its bone runs down the eye from the top. The eye bulges
// between the bone's two ends, so a lid that is only part way down leans out over it.
function setLid( side, closed ) {

	const lid = face[ side ].lid;
	const drawn = closed > LID_HIDE ? 1 : 0;
	lid.scale.set( drawn, drawn * closed, drawn );
	lid.quaternion.copy( lidRest[ side ] ).multiply( tmpQ.setFromEuler( tmpE.set( - LID_LEAN * ( 1 - closed ), 0, 0 ) ) );

}

function updateFace( dt, breath ) {

	updateBlink( dt );
	updateEars( dt );

	expr.narrowNow = ease( expr.narrowNow, expr.narrow, 6, dt );
	expr.browRaiseNow = ease( expr.browRaiseNow, expr.browRaise, 6, dt );

	for ( const s of [ 'L', 'R' ] ) {

		const f = face[ s ];
		// lid: open value + narrow squint + blink (blink wins)
		const closed = Math.max( expr.blinkNow[ s ], 0.45 * expr.narrowNow );
		setLid( s, closed );
		// brow: follows the lid a little on blinks, drops when narrowing, raises on demand.
		// Its position is in Head space, where +Y is up.
		let drop = 0.35 * expr.blinkNow[ s ] * 0.04 + 0.05 * expr.narrowNow - 0.045 * expr.browRaiseNow;
		drop -= 0.0025 * breath;   // breathing carries the brows very slightly
		f.brow.position.copy( f.browRestPos );
		f.brow.position.y -= drop;

	}

	// mouth: explicit expression or speech amplitude
	const open = Math.max( expr.mouthOpen, speechAmp );
	const wide = Math.max( expr.mouthWide, speechAmp * 0.5 );
	expr.mouthOpenNow = ease( expr.mouthOpenNow, open, 22, dt );
	expr.mouthWideNow = ease( expr.mouthWideNow, wide, 14, dt );
	face.mouth.scale.set(
		THREE.MathUtils.lerp( 0.4, 1.3, expr.mouthWideNow ),
		THREE.MathUtils.lerp( 0.05, 1.0, expr.mouthOpenNow ),
		1
	);

}

function updateHead( dt, breath ) {

	lookPoint.lerp( lookGoal, 1 - Math.exp( - HEAD_SMOOTH * dt ) );

	head.getWorldPosition( tmpV );
	const dir = tmpV2.subVectors( lookPoint, tmpV ).normalize();
	const fwd = tmpV.set( 0, 0, 1 );   // rest forward in world space
	const angle = fwd.angleTo( dir );
	tmpQ.setFromUnitVectors( fwd, dir );
	if ( angle > HEAD_MAX_ANGLE ) tmpQ.slerp( tmpQ2.identity(), 1 - HEAD_MAX_ANGLE / angle );
	// breathing: a slow nod in counter-phase to the torso plus a faint roll
	tmpE.set( - 0.012 * breath, 0, 0.006 * Math.sin( elapsed * 2 * Math.PI / ( BREATH_PERIOD * 1.6 ) ) );
	tmpQ.multiply( tmpQ3.setFromEuler( tmpE ) );

	// local = parentInv * delta * parent * rest
	head.parent.getWorldQuaternion( parentQ );
	parentQInv.copy( parentQ ).invert();
	head.quaternion.copy( parentQInv ).multiply( tmpQ ).multiply( parentQ ).multiply( headRestQuat );

}

function updateArms( dt, now, linkVisible ) {

	// Presenting owns the arms while it runs. Otherwise: hovering a post title
	// puts the nearer paw on the title and opens the other to the viewer, and
	// failing that the arm on the cursor's side points; the other rests.
	const pointAt = { L: null, R: null };
	if ( presenting() ) {

		presentArms( now, pointAt );

	} else if ( linkVisible ) {

		// The nearer one, or the arm would have to cross in front of the face.
		const near = linkPoint.x >= 0 ? 'L' : 'R', far = near === 'L' ? 'R' : 'L';
		pointAt[ near ] = pointTo( near, linkPoint, SHOW_PALM, 0, POINT_LIMIT.yHi );
		const [ x, y, z ] = INVITE.fingers;
		pointAt[ far ] = aim[ far ].set( tmpV.copy( camera.position ).setY( INVITE_Y ), INVITE.palm, far === 'L' ? [ x, y, z ] : [ - x, y, z ] );

	} else if ( pointerInHotzone ) {

		greet( pointAt );

	}

	const k = 1 - Math.exp( - ARM_SMOOTH * dt );
	let moved = false;
	for ( const side of [ 'L', 'R' ] ) {

		const arm = arms[ side ];
		const to = pointAt[ side ];
		if ( to ) {

			arm.upper.getWorldPosition( tmpV );
			tmpV2.subVectors( to.point, tmpV ).normalize();
			arm.goal.copy( tmpV ).addScaledVector( tmpV2, ARM_REACH );

		} else {

			arm.goal.copy( arm.restTarget );

		}

		// Going to rest is the way out in reverse, solved all the way down, so an arm
		// called back half way carries on from where it is.
		const turning = turnPaw( arm, to, k );
		const reaching = arm.target.distanceToSquared( arm.goal ) > ( to ? 1e-8 : 1e-6 );
		if ( reaching ) arm.target.lerp( arm.goal, k );
		arm.solve = turning || reaching;
		if ( arm.solve ) moved = true;
		else if ( ! to ) {

			// There, near enough: settle on the authored pose rather than an IK solution
			for ( const [ bone, rest ] of arm.restPose ) {

				if ( bone.quaternion.angleTo( rest ) <= 1e-4 ) continue;
				bone.quaternion.slerp( rest, k );
				moved = true;

			}

		}

		arm.ik.position.copy( arm.ik.parent.worldToLocal( tmpV.copy( arm.target ) ) );

	}

	return moved;

}

// Ease the paw towards the way this aim wants it, or back in line with the arm when
// there is none. True while it is still turning.
function turnPaw( arm, to, k ) {

	const bent = to !== null && to.bent;
	arm.homing = to === null;
	if ( to ) arm.palm.copy( to.palm );
	else arm.rollGoal = 0;
	if ( bent ) {

		// with the wrist straight there is nothing to swing round from
		if ( arm.bend < 0.02 ) arm.fingers.copy( to.fingers );
		else arm.fingers.lerp( to.fingers, k ).normalize();

	}
	const bend = bent ? 1 : 0;
	arm.bend += ( bend - arm.bend ) * k;
	arm.roll += ( arm.rollGoal - arm.roll ) * k;
	return Math.abs( bend - arm.bend ) + Math.abs( arm.rollGoal - arm.roll )
		+ ( bent ? arm.fingers.distanceTo( to.fingers ) : 0 ) > 1e-3;

}

const foreQ = new THREE.Quaternion();
const handQ = new THREE.Quaternion();
const bendQ = new THREE.Quaternion();
const rollQ = new THREE.Quaternion();
const axis = new THREE.Vector3();
const aimed = new THREE.Vector3();
const facing = new THREE.Vector3();

// The line of the forearm, and the paw as IK and the rest pose leave it.
function readForearm( arm ) {

	arm.upper.updateWorldMatrix( false, true );
	arm.fore.getWorldPosition( tmpV );
	arm.hand.getWorldPosition( axis ).sub( tmpV ).normalize();
	arm.fore.getWorldQuaternion( foreQ );
	handQ.copy( foreQ ).multiply( arm.handRest );

}

// Lean `from` towards the way the fingers should point, as far as the wrist allows.
function leanWrist( arm, from ) {

	const off = from.angleTo( arm.fingers );
	aimed.copy( from );
	if ( off > 1e-3 && arm.bend > 0 ) {

		tmpV.crossVectors( from, arm.fingers ).normalize();
		aimed.applyAxisAngle( tmpV, arm.bend * Math.min( off, WRIST_BEND ) );

	}
	return bendQ.setFromUnitVectors( from, aimed );

}

// Turn a bone about an axis given in world space.
function rollBone( bone, about, angle ) {

	bone.getWorldQuaternion( tmpQ2 ).premultiply( rollQ.setFromAxisAngle( about, angle ) );
	bone.parent.getWorldQuaternion( parentQInv ).invert();
	bone.quaternion.copy( parentQInv ).multiply( tmpQ2 );

}

// IK puts the wrist in place and leaves the paw however the arm happened to roll. Turn
// it to face the way the gesture wants: a roll shared along the arm, then a bend at the
// wrist. The roll is eased as an angle (turnPaw) rather than taken straight from the
// pose, because the angle wanted jumps from one side to the other as it passes 180.
function orientPaw( arm ) {

	readForearm( arm );
	// Pads as they are and as wanted, both seen square on to the forearm.
	facing.copy( arm.palm ).applyQuaternion( leanWrist( arm, axis ).invert() ).projectOnPlane( axis );
	aimed.copy( arm.palmRest ).applyQuaternion( handQ ).projectOnPlane( axis );
	if ( ! arm.homing && facing.lengthSq() > 0.01 ) {

		const angle = Math.atan2( tmpV.crossVectors( aimed, facing ).dot( axis ), aimed.dot( facing ) );
		arm.rollGoal = THREE.MathUtils.clamp( angle, - MAX_ROLL, MAX_ROLL );

	}

	// Swing the elbow a little round the line from shoulder to wrist: the wrist stays put.
	arm.upper.getWorldPosition( tmpV );
	arm.hand.getWorldPosition( tmpV2 ).sub( tmpV ).normalize();
	rollBone( arm.upper, tmpV2, arm.roll * SHOULDER_ROLL );
	readForearm( arm );

	const roll = arm.roll * ( 1 - SHOULDER_ROLL );
	handQ.premultiply( rollQ.setFromAxisAngle( axis, roll ) );
	handQ.premultiply( leanWrist( arm, facing.set( 0, 1, 0 ).applyQuaternion( handQ ) ) );
	rollBone( arm.fore, axis, roll * FOREARM_ROLL );
	foreQ.premultiply( rollQ );
	arm.hand.quaternion.copy( foreQ ).invert().multiply( handQ );

}

function solveArms() {

	scene.updateMatrixWorld( true );
	for ( const side of [ 'L', 'R' ] ) {

		const arm = arms[ side ];
		if ( ! arm.solve ) continue;
		// Solving from rest every frame keeps the elbow bend deterministic
		for ( const [ bone, rest ] of arm.restPose ) bone.quaternion.copy( rest );
		arm.upper.updateMatrixWorld( true );
		ikSolver.updateOne( arm.chain );
		orientPaw( arm );

	}

}

function animate() {

	// At rest, skip frames down to REST_FPS. The few ms of slack land a 60Hz
	// display on every third frame rather than every fourth.
	const now = performance.now();
	if ( resting( now ) && now - lastFrameAt < 1000 / REST_FPS - 4 ) return;
	lastFrameAt = now;

	timer.update();
	const dt = Math.min( timer.getDelta(), 0.1 );
	if ( layoutQueued ) { layoutQueued = false; layout(); }
	measure();
	placePin( dt );
	if ( ! skinned ) {

		if ( needsRender ) { renderer.render( scene, camera ); needsRender = false; }
		return;

	}

	elapsed += dt;
	const linkVisible = geo.linkVisible;
	updateLookTargets( now );

	// Interaction-driven expression: brows up for a hovered title, squint a little
	// at the cursor when it is being followed, otherwise relax. Presenting keeps
	// a lighter brow raise on the beats where it addresses the room.
	if ( presenting() ) {

		expr.narrow = 0;
		expr.browRaise = present.gazeCamera ? 0.35 : 0.15;

	} else {

		expr.narrow = ( ! linkVisible && pointerInHotzone ) ? 0.35 : 0;
		expr.browRaise = linkVisible ? 0.6 : 0;

	}

	const breath = updateBreath();
	updateHead( dt, breath );
	updateFace( dt, breath );
	armsMoving = updateArms( dt, now, linkVisible );
	if ( armsMoving ) solveArms();

	// Breathing never settles, so every frame that gets this far renders. A
	// hidden tab gets no frames at all.
	renderer.render( scene, camera );
	needsRender = false;

}
