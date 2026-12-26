// Lip-sync: turns a narration's word timings into mouth poses for the avatar.
//
// The cue track says when each word is spoken, not how, so the sounds are guessed from
// the spelling and spread over the time the word takes. English spelling is a poor guide
// to vowels but a good one to the sounds a viewer actually reads off a mouth: lips shut
// for m/b/p, lip under the teeth for f/v, a ring for "oo" and w, wide for "ee".
//
// Working from the text rather than the loudness lets the mouth get there first, as real
// ones do, and needs nothing from the audio but its clock.

// What a mouth can do. jaw, and the avatar's lip shapes, 0..1; `rest` is the small mouth he
// has when he is not talking. Big on purpose: he is a cartoon, seen from across a page.
export const POSE_KEYS = [ 'jaw', 'rest', 'wide', 'round', 'upper', 'tuck', 'tongue' ];

const pose = ( jaw, wide, round, upper = 0, tuck = 0, tongue = 0, rest = 0 ) => [ jaw, rest, wide, round, upper, tuck, tongue ];

export const REST = pose( 0, 0, 0, 0, 0, 0, 1 );
const PAUSE = pose( 0.03, 0.22, 0, 0, 0, 0, 0.45 );       // between phrases: nearly shut, not yet settled

// `hold` is how firmly a sound keeps its own shape rather than its neighbours'; `long` its
// share of the word.
const SOUNDS = {
	AA: { pose: pose( 1.00, 0.62, 0.00, 0.75, 0, 0.4 ), hold: 1, long: 2.4 },            // father, my
	AE: { pose: pose( 0.78, 0.92, 0.00, 0.70, 0, 0.4 ), hold: 1, long: 2.1 },            // cat
	EH: { pose: pose( 0.55, 0.85, 0.00, 0.50, 0, 0.3 ), hold: 1, long: 1.8 },            // bed
	IH: { pose: pose( 0.34, 0.80, 0.00, 0.40 ), hold: 0.9, long: 1.5 },          // bit
	EE: { pose: pose( 0.24, 1.00, 0.00, 0.55 ), hold: 1, long: 2.2 },            // see
	UH: { pose: pose( 0.52, 0.45, 0.00, 0.35 ), hold: 0.9, long: 1.5 },          // cup, about
	AO: { pose: pose( 0.90, 0.35, 0.50, 0.45 ), hold: 1, long: 2.1 },            // hot, law
	OH: { pose: pose( 0.70, 0.25, 0.80, 0.20 ), hold: 1, long: 2.2 },            // go
	OO: { pose: pose( 0.10, 0.00, 1.00, 0.00 ), hold: 1, long: 2.1 },            // you
	ER: { pose: pose( 0.34, 0.15, 0.55, 0.25 ), hold: 0.9, long: 1.8 },          // her
	MB: { pose: pose( 0.00, 0.34, 0.00, 0.00 ), hold: 1, long: 1.3, shut: true },
	FV: { pose: pose( 0.10, 0.55, 0.00, 0.60, 1.00 ), hold: 1, long: 1.2 },
	W: { pose: pose( 0.02, 0.00, 1.00, 0.00 ), hold: 0.95, long: 1.0 },
	R: { pose: pose( 0.24, 0.10, 0.60, 0.20 ), hold: 0.55, long: 0.9 },
	L: { pose: pose( 0.38, 0.55, 0.00, 0.45, 0, 1.0 ), hold: 0.6, long: 0.9 },
	TH: { pose: pose( 0.26, 0.60, 0.00, 0.45, 0, 1.0 ), hold: 0.7, long: 1.0 },
	TD: { pose: pose( 0.16, 0.65, 0.00, 0.45, 0, 0.7 ), hold: 0.6, long: 0.8 },
	S: { pose: pose( 0.08, 0.85, 0.00, 0.55 ), hold: 0.75, long: 1.0 },
	CH: { pose: pose( 0.14, 0.10, 0.70, 0.50 ), hold: 0.8, long: 1.1 },
	K: { pose: pose( 0.32, 0.50, 0.00, 0.25 ), hold: 0.35, long: 0.8 },
};
const VOWELS = new Set( [ 'AA', 'AE', 'EH', 'IH', 'EE', 'UH', 'AO', 'OH', 'OO', 'ER' ] );

// Common words whose spelling would mislead the rules below.
const SPOKEN = Object.fromEntries( Object.entries( {
	a: 'UH', the: 'TH UH', of: 'AO FV', to: 'TD OO', do: 'TD OO', into: 'IH TD TD OO', who: 'OO', you: 'EE OO', your: 'EE AO', youre: 'EE AO',
	one: 'W UH TD', once: 'W UH TD S', two: 'TD OO', was: 'W AO S', what: 'W AO TD', are: 'AA', have: 'AE FV', give: 'K IH FV',
	live: 'L IH FV', love: 'L UH FV', above: 'UH MB UH FV', move: 'MB OO FV', prove: 'MB R OO FV', said: 'S EH TD', says: 'S EH S',
	were: 'W ER', where: 'W EH', there: 'TH EH', their: 'TH EH', theyre: 'TH EH', here: 'EE ER', some: 'S UH MB', come: 'K UH MB', done: 'TD UH TD',
	does: 'TD UH S', doesnt: 'TD UH S TD', any: 'EH TD EE', many: 'MB EH TD EE', would: 'W OO TD', could: 'K OO TD', should: 'CH OO TD',
	people: 'MB EE MB L', data: 'TD EE TD UH', business: 'MB IH S TD EH S', put: 'MB OO TD', i: 'AA EE', im: 'AA EE MB', id: 'AA EE TD',
	ive: 'AA EE FV', ill: 'AA EE L', be: 'MB EE', he: 'EE', she: 'CH EE', we: 'W EE', me: 'MB EE', no: 'TD OH', so: 'S OH', go: 'K OH',
	know: 'TD OH', now: 'TD AA OO', how: 'AA OO', only: 'OH TD L EE', own: 'OH TD', show: 'CH OH', low: 'L OH', grow: 'K R OH',
	idea: 'AA EE TD EE UH', sure: 'CH AO', great: 'K R EH EE TD', use: 'EE OO S', used: 'EE OO S TD', hour: 'AA OO ER', our: 'AA OO ER',
	through: 'TH R OO', enough: 'IH TD UH FV', build: 'MB IH L TD', built: 'MB IH L TD', building: 'MB IH L TD IH K', women: 'W IH MB EH TD',
} ).map( ( [ word, sounds ] ) => [ word, sounds.split( ' ' ) ] ) );

const LETTERS = Object.fromEntries( Object.entries( {
	a: 'EH EE', b: 'MB EE', c: 'S EE', d: 'TD EE', e: 'EE', f: 'EH FV', g: 'CH EE', h: 'EH EE CH', i: 'AA EE', j: 'CH EH EE',
	k: 'K EH EE', l: 'EH L', m: 'EH MB', n: 'EH TD', o: 'OH OO', p: 'MB EE', q: 'K EE OO', r: 'AA', s: 'EH S', t: 'TD EE', u: 'EE OO',
	v: 'FV EE', w: 'TD UH MB L EE OO', x: 'EH K S', y: 'W AA EE', z: 'S EH TD',
} ).map( ( [ letter, sounds ] ) => [ letter, sounds.split( ' ' ) ] ) );

// Spelling to sounds. The first rule that matches where the word has got to wins, so longer
// spellings come first. `$` is the end of the word.
const C = '[bcdfghjklmnpqrstvwxz]';
const RULES = [
	[ 'tion', 'CH UH TD' ], [ 'sion', 'CH UH TD' ], [ 'cious|tious', 'CH UH S' ], [ 'ture', 'CH ER' ],
	[ 'archi', 'AA K IH' ], [ 'a(?=nge)', 'EH EE' ], [ 'eigh', 'EH EE' ], [ 'ough(?=t)', 'AO' ], [ 'ough', 'OH' ], [ 'augh', 'AO' ], [ 'igh', 'AA EE' ],
	[ 'tch|ch|sh|dg(?=e)', 'CH' ], [ 'th', 'TH' ], [ 'ph', 'FV' ], [ 'wh', 'W' ], [ 'qu', 'K W' ], [ 'ck', 'K' ], [ 'wr', 'R' ], [ 'kn', 'TD' ],
	[ 'ng$', 'K' ], [ 'mb$', 'MB' ], [ 'gh', '' ], [ 'le$', 'L' ],
	[ 'ee|ea|ie|ei', 'EE' ], [ 'ey$', 'EE' ], [ 'oo|ew|ue|ui|eu', 'OO' ], [ 'ou|ow', 'AA OO' ], [ 'oi|oy', 'OH EE' ], [ 'ai|ay|ey', 'EH EE' ],
	[ 'au|aw', 'AO' ], [ 'oa|oe', 'OH' ], [ 'are$', 'EH' ], [ 'ar', 'AA' ], [ 'er|ir|ur', 'ER' ], [ 'or', 'AO' ],
	[ `a(?=${ C }e(s|d)?$)`, 'EH EE' ], [ `i(?=${ C }e(s|d)?$)`, 'AA EE' ], [ `o(?=${ C }e(s|d)?$)`, 'OH OO' ],
	[ `u(?=${ C }e(s|d)?$)`, 'OO' ], [ `e(?=${ C }e(s|d)?$)`, 'EE' ],
	[ 'es$|ed$', '=' ], [ 'e$', '' ], [ 'y$', 'EE' ], [ 'o$', 'OH' ], [ '^y', 'EE' ],
	[ 'a', 'AE' ], [ 'e', 'EH' ], [ 'i|y', 'IH' ], [ 'o', 'AO' ], [ 'u', 'UH' ],
	[ '[mbp]+', 'MB' ], [ '[fv]+', 'FV' ], [ 'w', 'W' ], [ 'r+', 'R' ], [ 'l+', 'L' ], [ '[td]+|n+', 'TD' ],
	[ 'c(?=[eiy])|s+|z+', 'S' ], [ 'x', 'K S' ], [ 'j|g(?=[ei])', 'CH' ], [ '[ckgq]+', 'K' ], [ 'h', '' ],
].map( ( [ spelling, sounds ] ) => [ new RegExp( spelling, 'y' ), sounds ] );

const ONES = [ 'zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten', 'eleven', 'twelve',
	'thirteen', 'fourteen', 'fifteen', 'sixteen', 'seventeen', 'eighteen', 'nineteen' ];
const TENS = [ '', '', 'twenty', 'thirty', 'forty', 'fifty', 'sixty', 'seventy', 'eighty', 'ninety' ];

function numberWords( n ) {

	if ( n < 20 ) return [ ONES[ n ] ];
	if ( n < 100 ) return [ TENS[ Math.floor( n / 10 ) ], ...( n % 10 ? [ ONES[ n % 10 ] ] : [] ) ];
	const [ size, name ] = n >= 1e9 ? [ 1e9, 'billion' ] : n >= 1e6 ? [ 1e6, 'million' ] : n >= 1000 ? [ 1000, 'thousand' ] : [ 100, 'hundred' ];
	return [ ...numberWords( Math.floor( n / size ) ), name, ...( n % size ? numberWords( n % size ) : [] ) ];

}

function digitWords( digits ) {

	if ( digits.length > 9 || ( digits.length > 1 && digits[ 0 ] === '0' ) ) return [ ...digits ].map( ( d ) => ONES[ d ] );
	const n = Number( digits );
	// Years are read in pairs: twenty twenty-six.
	if ( digits.length === 4 && n >= 1100 && n < 2100 && n % 1000 >= 10 && n % 100 ) return [ ...numberWords( Math.floor( n / 100 ) ), ...numberWords( n % 100 ) ];
	return numberWords( n );

}

function spell( word ) {

	if ( SPOKEN[ word ] ) return SPOKEN[ word ];
	if ( word.length === 1 ) return LETTERS[ word ];
	if ( ! /[aeiouy]/.test( word ) ) return [ ...word ].flatMap( ( c ) => LETTERS[ c ] );       // "sql", "html"
	if ( /^[^aeiou]+y$/.test( word ) ) return [ ...spell( `${ word.slice( 0, - 1 ) }a` ).slice( 0, - 1 ), 'AA', 'EE' ];    // "my", "why"
	const out = [];
	let at = 0;
	while ( at < word.length ) {

		let step = 1;
		for ( const [ spelling, sounds ] of RULES ) {

			spelling.lastIndex = at;
			const hit = spelling.exec( word );
			if ( ! hit ) continue;
			step = hit[ 0 ].length;
			// "-es" and "-ed" are only a syllable after a sound they would blur into.
			if ( sounds === '=' ) {

				const after = out[ out.length - 1 ], es = hit[ 0 ] === 'es';
				if ( es ? after === 'S' || after === 'CH' : /[td]/.test( word[ at - 1 ] ) ) out.push( 'IH' );
				out.push( es ? 'S' : 'TD' );

			} else if ( sounds ) out.push( ...sounds.split( ' ' ) );
			break;

		}
		at += step;

	}
	return out;

}

// The sounds in one word of the script, as written: "Hello,", "IT", "2026", "e.g.".
export function soundsOf( written ) {

	const out = [];
	for ( const [ part ] of written.replace( /[\u2019']/g, '' ).normalize( 'NFD' ).replace( /[\u0300-\u036f]/g, '' ).matchAll( /\d+|[A-Za-z]+|[&%]/g ) ) {

		if ( /\d/.test( part ) ) out.push( ...digitWords( part ).flatMap( spell ) );
		else if ( part === '&' ) out.push( ...spell( 'and' ) );
		else if ( part === '%' ) out.push( ...spell( 'percent' ) );
		else if ( /^[A-Z]{2,4}s?$/.test( part ) && ! SPOKEN[ part.toLowerCase() ] ) out.push( ...[ ...part.toLowerCase() ].flatMap( ( c ) => LETTERS[ c ] ) );
		else out.push( ...spell( part.toLowerCase() ) );

	}
	// "internet": n and t are one movement of the tongue, not two.
	return out.filter( ( sound, i ) => VOWELS.has( sound ) || sound !== out[ i - 1 ] );

}

const LEAD = 0.055;          // seconds the lips run ahead of the voice; includes the avatar's own easing
const BREATH_GAP = 0.13;     // a silence longer than this is one the mouth shuts for
const SETTLE_GAP = 0.55;     // ... and one it goes all the way back to rest for
const SHUT_HOLD = 0.32;      // share of its time a closed-lip sound stays fully closed, either side of the middle

const mix = ( a, b, t ) => a.map( ( v, i ) => v + ( b[ i ] - v ) * t );

export class Lipsync {

	// words: [ [ start, end, text ], ... ] in seconds, as in the cue track.
	constructor( words ) {

		this.times = [];
		this.poses = [];
		this.at_ = 0;
		this.out = Object.fromEntries( POSE_KEYS.map( ( k ) => [ k, 0 ] ) );
		const said = ( words || [] ).map( ( [ start, end, text ] ) => ( { start, end, sounds: soundsOf( String( text ) ) } ) )
			.filter( ( w ) => w.sounds.length && w.end > w.start );
		said.forEach( ( word, i ) => {

			const before = i ? word.start - said[ i - 1 ].end : Infinity;
			if ( before > BREATH_GAP ) this.silence( i ? said[ i - 1 ].end : null, word.start );
			this.word( word );

		} );
		if ( said.length ) this.silence( said[ said.length - 1 ].end, null );

	}

	key( time, shape ) {

		const last = this.times.length ? this.times[ this.times.length - 1 ] : - Infinity;
		this.times.push( Math.max( time, last + 1e-4 ) );
		this.poses.push( shape );

	}

	silence( from, to ) {

		const gap = from === null || to === null ? Infinity : to - from;
		const shape = gap > SETTLE_GAP ? REST : PAUSE;
		const ease = Math.min( 0.16, gap / 2 );
		if ( from !== null ) this.key( from + ease, shape );
		if ( to !== null && gap > 2 * ease ) this.key( to - Math.min( 0.09, ease ), shape );

	}

	word( { start, end, sounds } ) {

		const total = sounds.reduce( ( sum, s ) => sum + SOUNDS[ s ].long, 0 );
		let at = start;
		sounds.forEach( ( name, i ) => {

			const sound = SOUNDS[ name ];
			const long = ( end - start ) * sound.long / total;
			let shape = sound.pose;
			if ( VOWELS.has( name ) ) {

				// A vowel that is dwelt on opens further than one that is hurried past.
				shape = [ ...shape ];
				shape[ 0 ] *= Math.min( 1.1, 0.72 + 2.2 * long );

			} else if ( sound.hold < 1 ) {

				// Most consonants are shaped by the vowel they lead to, or have just left.
				const near = sounds.slice( i + 1 ).find( ( s ) => VOWELS.has( s ) ) || sounds.slice( 0, i ).reverse().find( ( s ) => VOWELS.has( s ) );
				if ( near ) shape = mix( SOUNDS[ near ].pose, shape, sound.hold );

			}
			const middle = at + long / 2;
			if ( sound.shut ) {

				this.key( middle - long * SHUT_HOLD, shape );
				this.key( middle + long * SHUT_HOLD, shape );

			} else this.key( middle, shape );
			at += long;

		} );

	}

	// The pose at a moment of the narration. The object returned is reused.
	at( time ) {

		const { times, poses, out } = this;
		const t = time + LEAD;
		let i = this.at_;
		if ( i >= times.length || times[ i ] > t || ( times[ i + 1 ] ?? Infinity ) <= t ) {

			let low = 0, high = times.length;       // first key after t
			while ( low < high ) { const mid = ( low + high ) >> 1; if ( times[ mid ] <= t ) low = mid + 1; else high = mid; }
			i = this.at_ = Math.max( 0, low - 1 );

		}
		const a = poses[ i ] || REST, b = poses[ i + 1 ] || a;
		let k = times.length > i + 1 ? Math.min( 1, Math.max( 0, ( t - times[ i ] ) / ( times[ i + 1 ] - times[ i ] ) ) ) : 0;
		k = k * k * ( 3 - 2 * k );
		POSE_KEYS.forEach( ( name, n ) => { out[ name ] = a[ n ] + ( b[ n ] - a[ n ] ) * k; } );
		return out;

	}

}
