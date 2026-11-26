import assert from 'node:assert/strict';
import test from 'node:test';
import { mkdtemp, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import type { IExecuteFunctions } from 'n8n-workflow';
import { AriadneDiscordWebhook, validateWebhookUrl } from './AriadneDiscordWebhook.node';

const secret = 'https://discord.com/api/webhooks/123456789012345678/abcdefghijklmnopqrstuvwxyz';
const secondSecret = 'https://discord.com/api/webhooks/234567890123456789/bcdefghijklmnopqrstuvwxyz';
const payload = {
	flags: 32768,
	allowed_mentions: { parse: [] },
	components: [{ type: 10, content: '**Ariadne card**' }],
};
const config = {
	version: 1,
	updated_at: '2026-11-15T00:00:00Z',
	stage3_activated_at: '2026-11-01T00:00:00Z',
	sources: [{ id: 'UC1234567890123456789012', name: 'Example', destination: 'news_example', enabled: true }],
	destinations: [
		{ id: 'news_example', name: 'Example destination', discord_channel_id: '888888888888888888' },
		{ id: 'news_other', name: 'Other destination', discord_channel_id: '777777777777777777' },
	],
	webhooks: { news_example: secret, news_other: secondSecret },
};

async function writeConfig() {
	const directory = await mkdtemp(join(tmpdir(), 'ariadne-following-test-'));
	const path = join(directory, 'following-config.json');
	await writeFile(path, JSON.stringify(config), 'utf8');
	const prior = process.env.ARIADNE_FOLLOWING_CONFIG_PATH;
	process.env.ARIADNE_FOLLOWING_CONFIG_PATH = path;
	return async () => {
		if (prior === undefined) delete process.env.ARIADNE_FOLLOWING_CONFIG_PATH;
		else process.env.ARIADNE_FOLLOWING_CONFIG_PATH = prior;
		await rm(directory, { recursive: true, force: true });
	};
}

function context(options: {
	input?: Array<{ json: Record<string, unknown> }>;
	operation?: string;
	destination?: string;
	response?: Record<string, unknown>;
	requestError?: Error;
	requestErrors?: Error[];
} = {}) {
	const calls: unknown[] = [];
	let requestIndex = 0;
	const ctx = {
		getInputData: () => options.input || [],
		getNodeParameter: (name: string, _index: number, fallback?: unknown) =>
			name === 'operation' ? options.operation || fallback || 'send' : name === 'destination' ? options.destination || '' : fallback,
		getNode: () => ({ name: 'Ariadne Discord Webhook' }),
		helpers: {
			request: async (request: unknown) => {
				calls.push(request);
				const error = options.requestErrors?.[requestIndex++] || options.requestError;
				if (error) throw error;
				return options.response || { statusCode: 200, body: { id: '999999999999999999', channel_id: '888888888888888888', timestamp: '2026-11-04T00:00:00Z' }, headers: {} };
			},
		},
	};
	return { ctx: ctx as unknown as IExecuteFunctions, calls };
}

test('validates the configured Discord webhook origin and URL path', () => {
	assert.equal(validateWebhookUrl(secret), secret);
	for (const value of [
		'https://evil.example/api/webhooks/123456789012345678/abcdefghijklmnopqrstuvwxyz',
		`${secret}?leak=1`,
		'https://discord.com@evil.example/api/webhooks/123456789012345678/abcdefghijklmnopqrstuvwxyz',
	]) assert.throws(() => validateWebhookUrl(value));
});

test('reads current source and destination lists without exposing webhook URLs', async () => {
	const cleanup = await writeConfig();
	try {
		const { ctx } = context({ operation: 'readRegistry', input: [{ json: {} }] });
		const [[output]] = await new AriadneDiscordWebhook().execute.call(ctx);
		assert.equal((output.json.sources as Array<Record<string, unknown>>).length, 1);
		assert.equal((output.json.destinations as Array<Record<string, unknown>>)[0].discord_channel_id, '888888888888888888');
		assert.equal(JSON.stringify(output).includes(secret), false);
		assert.equal(JSON.stringify(output).includes(secondSecret), false);
	} finally {
		await cleanup();
	}
});

test('reports a safe filesystem error code when the shared registry cannot be read', async () => {
	const directory = await mkdtemp(join(tmpdir(), 'ariadne-following-missing-'));
	const missingPath = join(directory, 'missing.json');
	const prior = process.env.ARIADNE_FOLLOWING_CONFIG_PATH;
	process.env.ARIADNE_FOLLOWING_CONFIG_PATH = missingPath;
	try {
		const { ctx: registryContext } = context({ operation: 'readRegistry', input: [{ json: {} }] });
		await assert.rejects(
			() => new AriadneDiscordWebhook().execute.call(registryContext),
			(error: Error & { description?: string }) => {
				assert.match(error.message, /Following configuration file could not be read/);
				assert.match(String(error.description), /ENOENT/);
				return true;
			},
		);

		const { ctx: sendContext } = context({ input: [{ json: { delivery_key: 'missing-config-test' } }] });
		const [[output]] = await new AriadneDiscordWebhook().execute.call(sendContext);
		assert.equal(output.json.statusCode, 0);
		assert.match(String(output.json.error), /ENOENT/);
		assert.equal(JSON.stringify(output).includes(missingPath), false);
	} finally {
		if (prior === undefined) delete process.env.ARIADNE_FOLLOWING_CONFIG_PATH;
		else process.env.ARIADNE_FOLLOWING_CONFIG_PATH = prior;
		await rm(directory, { recursive: true, force: true });
	}
});

test('sends Components V2 cards using the candidate destination and returns safe metadata', async () => {
	const cleanup = await writeConfig();
	try {
		const state = { destination: 'news_example', discord_channel_id: '888888888888888888', payload };
		const { ctx, calls } = context({ input: [{ json: { state_json: JSON.stringify(state), delivery_key: 'video:news_example:888888888888888888' } }] });
		const [[output]] = await new AriadneDiscordWebhook().execute.call(ctx);
		const request = calls[0] as Record<string, unknown>;
		assert.equal(request.method, 'POST');
		assert.equal(request.url, `${secret}?wait=true&with_components=true`);
		assert.deepEqual(request.body, payload);
		assert.equal((output.json.body as Record<string, unknown>).id, '999999999999999999');
		assert.equal(output.json.statusCode, 200);
		assert.equal(JSON.stringify(output).includes(secret), false);
	} finally {
		await cleanup();
	}
});

test('a failed destination does not stop later delivery items', async () => {
	const cleanup = await writeConfig();
	try {
		const first = { destination: 'news_example', discord_channel_id: '888888888888888888', payload };
		const second = { destination: 'news_other', discord_channel_id: '777777777777777777', payload };
		const { ctx, calls } = context({
			input: [
				{ json: { state_json: JSON.stringify(first), delivery_key: 'one' } },
				{ json: { state_json: JSON.stringify(second), delivery_key: 'two' } },
			],
			requestErrors: [new Error(`request failed for ${secret}`)],
		});
		const [output] = await new AriadneDiscordWebhook().execute.call(ctx);
		assert.equal(calls.length, 2);
		assert.match(String(output[0].json.error), /outcome may be uncertain/);
		assert.equal(output[0].json.statusCode, 0);
		assert.equal(output[1].json.statusCode, 200);
		assert.equal(JSON.stringify(output).includes(secret), false);
		assert.equal(JSON.stringify(output).includes(secondSecret), false);
	} finally {
		await cleanup();
	}
});

test('unknown destinations fail before send and do not abort the batch', async () => {
	const cleanup = await writeConfig();
	try {
		const unknown = { destination: 'news_missing', discord_channel_id: '888888888888888888', payload };
		const valid = { destination: 'news_other', discord_channel_id: '777777777777777777', payload };
		const { ctx, calls } = context({ input: [
			{ json: { state_json: JSON.stringify(unknown) } },
			{ json: { state_json: JSON.stringify(valid) } },
		] });
		const [output] = await new AriadneDiscordWebhook().execute.call(ctx);
		assert.equal(calls.length, 1);
		assert.equal(output[0].json.preSendFailure, true);
		assert.equal(output[1].json.statusCode, 200);
	} finally {
		await cleanup();
	}
});

test('inspects a destination using only safe Discord metadata', async () => {
	const cleanup = await writeConfig();
	try {
		const { ctx, calls } = context({ operation: 'inspect', destination: 'news_example', input: [{ json: {} }], response: { statusCode: 200, body: { id: '1', channel_id: '888888888888888888', name: 'News', url: secret }, headers: {} } });
		const [[output]] = await new AriadneDiscordWebhook().execute.call(ctx);
		assert.equal((calls[0] as Record<string, unknown>).method, 'GET');
		assert.deepEqual(output.json.body, { id: '1', channel_id: '888888888888888888', name: 'News' });
		assert.equal(JSON.stringify(output).includes(secret), false);
	} finally {
		await cleanup();
	}
});
