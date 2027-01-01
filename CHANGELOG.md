# Changelog

What each release changed for you, newest first. Each line is a commit's summary, linked to its full description and diff.

## 2.1.7 - 2027-01-01

### Fixes

- Require internetdata 3.8.3 to reject ambiguous base URLs at startup ([`063b6b7`](https://github.com/internetdata/sdk-python-fastapi/commit/063b6b76a8c77f00b8595299aa934e48dd726194))

## 2.1.6 - 2026-12-30

### Fixes

- Type hints: ip_selector may answer an address object, and on_warn may return a value ([`4566e96`](https://github.com/internetdata/sdk-python-fastapi/commit/4566e967657be7a7a1b601f0fea602da9b47abbd))
- Require internetdata 3.8.2: a negative depth or an @ past a base_url's host is refused ([`2f9da42`](https://github.com/internetdata/sdk-python-fastapi/commit/2f9da42b16ea24c9e57069dd774cdefd8974fec7))

## 2.1.5 - 2026-12-29

### Fixes

- The README's add_middleware line passes a type check ([`51b5470`](https://github.com/internetdata/sdk-python-fastapi/commit/51b5470f15e900861fcefe66387ba7eccfea3d77))
- Require internetdata 3.8.1: an address with its port is checked, not let through ([`b24e58a`](https://github.com/internetdata/sdk-python-fastapi/commit/b24e58adbb4decf6e2b81bfc7aa0f9cec22cfbb2))

## 2.1.4 - 2026-12-28

### Features

- Require internetdata 3.8.0: an async skip or ip_selector no longer lets visitors in ([`8c0d37c`](https://github.com/internetdata/sdk-python-fastapi/commit/8c0d37c647c1cdbf0db40e1772e0264aca803a82))

## 2.1.3 - 2026-12-27

### Fixes

- Require internetdata 3.7.1: the key is no longer printed, and a bad base_url stops the app at startup ([`ff383c6`](https://github.com/internetdata/sdk-python-fastapi/commit/ff383c6a4b5e5f0057312ed52dde34f0ebd94b8f))

## 2.1.2 - 2026-12-26

### Features

- Require internetdata 3.7.0: a wrong base URL is logged, and a base_url password is never printed ([`336eccb`](https://github.com/internetdata/sdk-python-fastapi/commit/336eccbac9492fb901db12f6c38197295d5c6a0d))

## 2.1.1 - 2026-12-24

### Fixes

- An on_blocked that returns nothing gets the 403, not a 500 ([`8fb0352`](https://github.com/internetdata/sdk-python-fastapi/commit/8fb0352c04e0764f6a9579a405a923b3d180acdd))
- An on_blocked that cannot be called stops the app from starting ([`e56a7a9`](https://github.com/internetdata/sdk-python-fastapi/commit/e56a7a96883835ef7529e135e3cc6ec924376952))

## 2.1.0 - 2026-12-24

### Features

- A mounted middleware now checks WebSocket handshakes too, refusing a blocked one before it is accepted, and block_if covers a router with a WebSocket route ([`d367fd3`](https://github.com/internetdata/sdk-python-fastapi/commit/d367fd3d7627155b55fad79c9c2a36af7d9cacda))
- Require internetdata 3.6.0: a refused key and a failed lookup are logged, and a long User-Agent no longer gets past a block ([`0ad8a1a`](https://github.com/internetdata/sdk-python-fastapi/commit/0ad8a1a3e0d7bdf04ec65f28315087239467fdc5))

### Fixes

- A misspelled option or an empty condition stops the app at startup ([`66f3563`](https://github.com/internetdata/sdk-python-fastapi/commit/66f3563e2b09c9b9710a7d2c3bc166547eb85219))

## 2.0.10 - 2026-12-23

### Fixes

- Require internetdata 3.5.1: the middleware warns once of a non-public client address, whatever the address ([`69d7e9d`](https://github.com/internetdata/sdk-python-fastapi/commit/69d7e9d1e56a2144d91816f3252e2ff94e4bc4ae))
- README: a server using no key has a quota of its own ([`cf7da47`](https://github.com/internetdata/sdk-python-fastapi/commit/cf7da47c828713a6aab6afe0852995de1afbae45))

## 2.0.9 - 2026-12-16

### Features

- Require internetdata 3.5.0: IP Place's is_place and place, and the capped answer's new message ([`9cace34`](https://github.com/internetdata/sdk-python-fastapi/commit/9cace344e9b3168681b25483dd1454a34ad2aa14))

## 2.0.8 - 2026-12-13

### Fixes

- Require internetdata 3.4.3: an optional member sent as null reads as absent, and a skip or selector that cannot be called is refused where the middleware is built ([`b7cc0f0`](https://github.com/internetdata/sdk-python-fastapi/commit/b7cc0f0ee76e23670e1a26300ca5d7d8c81c6aeb))

## 2.0.7 - 2026-12-12

### Fixes

- Require internetdata 3.4.2: a cache size or TTL no cache can keep is refused where the client is built ([`493c76b`](https://github.com/internetdata/sdk-python-fastapi/commit/493c76bdcd3db76f1e320a15b20f0c7742ddc787))

## 2.0.6 - 2026-12-12

### Fixes

- Require internetdata 3.4.1: the middleware refuses a bad retry count and block condition where it is built ([`d396c62`](https://github.com/internetdata/sdk-python-fastapi/commit/d396c628399a86cb9d245fc0de9e5a0f707409f7))

## 2.0.5 - 2026-12-11

### Features

- Require internetdata 3.4.0: allow_bots sends the User-Agent of 19 more named crawlers ([`7ecce62`](https://github.com/internetdata/sdk-python-fastapi/commit/7ecce62f5ea0f7bbceecb8befe85b437a2733be3))

## 2.0.4 - 2026-12-08

### Fixes

- Require internetdata 3.3.1: allow_bots sends the User-Agent of 36 more named crawlers ([`e7eb052`](https://github.com/internetdata/sdk-python-fastapi/commit/e7eb0522e0e37967b79fa28a93da07cf12e9ebd4))

## 2.0.3 - 2026-12-07

### Features

- Require internetdata 3.3.0: a spent quota's 429 is logged once a minute ([`0410d2f`](https://github.com/internetdata/sdk-python-fastapi/commit/0410d2fd1a436c1635744fce2aff6a20fd61437f))

## 2.0.2 - 2026-12-05

### Features

- Require internetdata 3.2.0: is_ispproxy and ispproxy ([`e89acbb`](https://github.com/internetdata/sdk-python-fastapi/commit/e89acbb21e891ae4616ce7d41dfc3a0e24a68996))

### Fixes

- Read every X-Forwarded-For line as one list ([`520d131`](https://github.com/internetdata/sdk-python-fastapi/commit/520d1310472539d021591c1a0b1219223bd47b98))
- Docs: a free key answers the basics on its quota ([`557497f`](https://github.com/internetdata/sdk-python-fastapi/commit/557497f27a493470d9ac221fbeb4186a78b026a0))

## 2.0.1 - 2026-12-03

### Features

- Require internetdata 3.1.0: reverse_ip, reverse_asn, reverse_ns, reverse_mx and a domain's company ([`ef10141`](https://github.com/internetdata/sdk-python-fastapi/commit/ef101419d0579e110e4ccf2b2ae880155a12bcf1))

## 2.0.0 - 2026-11-29

### Breaking changes

- Require internetdata 3.0.0: a capped answer fails the lookup, logged once a minute ([`1276d0f`](https://github.com/internetdata/sdk-python-fastapi/commit/1276d0f03b22b9221a24b7d65370d1d692fb58cc))

## 1.1.4 - 2026-11-29

### Features

- Require internetdata 2.24.0: a lookup answer without company and abuse reads ([`dee28ee`](https://github.com/internetdata/sdk-python-fastapi/commit/dee28eef1fdd6bfd8ed9204367d504b360d987f3))

## 1.1.3 - 2026-11-28

### Features

- Require internetdata 2.23.0: allow_bots sends only a crawler's User-Agent, at most four an address ([`0e34afb`](https://github.com/internetdata/sdk-python-fastapi/commit/0e34afb9b9ea15cf9180b1489cb06314fd748241))

## 1.1.2 - 2026-11-27

### Features

- Require internetdata 2.22.0: a keyless answer without the AS's type reads ([`494672c`](https://github.com/internetdata/sdk-python-fastapi/commit/494672ce2faea3e1cf6be3a8924f6ba0b7b7b635))

## 1.1.1 - 2026-11-26

### Features

- Require internetdata 2.21.0: a keyless answer without the bot, carrier, satellite and service flags reads ([`d1712e9`](https://github.com/internetdata/sdk-python-fastapi/commit/d1712e9e0ef2a481533af1b64d2bc3539171662e))

## 1.1.0 - 2026-11-25

### Features

- Require internetdata 2.20.0: a user agent with a lookup, and allow_bots in the middleware core ([`9081a5d`](https://github.com/internetdata/sdk-python-fastapi/commit/9081a5dd9d288e61de7daafcd5a71e273a40d346))
- Let a verified crawler through with allow_bots ([`4d4e6c1`](https://github.com/internetdata/sdk-python-fastapi/commit/4d4e6c1fd09e613739aa773e1057575ba973bcca))

## 1.0.8 - 2026-11-24

### Features

- Require internetdata 2.19.0: a block condition matches any element of a list member ([`5c0c87c`](https://github.com/internetdata/sdk-python-fastapi/commit/5c0c87ceb07779c39a328a8beb806d514ea8f920))

## 1.0.7 - 2026-11-23

### Fixes

- Require internetdata 2.18.1: whose operator an unverified bot names ([`6312d08`](https://github.com/internetdata/sdk-python-fastapi/commit/6312d08620d67e562b640027d584cc35a70f8b4b))

## 1.0.6 - 2026-11-22

### Features

- Require internetdata 2.18.0: whether a bot uses an address, and whose ([`834c786`](https://github.com/internetdata/sdk-python-fastapi/commit/834c786aa0ace83a1128c255c049dc5e2299cd80))

## 1.0.5 - 2026-11-20

### Features

- Require internetdata 2.17.0: a paid domain answer's hosting, co-hosted domains, home page, redirects and backlinks ([`e32c065`](https://github.com/internetdata/sdk-python-fastapi/commit/e32c065787a667c8e17dcb6408487a840741a204))

## 1.0.4 - 2026-11-20

### Features

- Require internetdata 2.16.0: a tier, standing, license type, format or outcome the API adds reads as served ([`152f365`](https://github.com/internetdata/sdk-python-fastapi/commit/152f365bebf301afe0977f050e7bd8296711b1af))

## 1.0.3 - 2026-11-19

### Fixes

- Require internetdata 2.15.2: a reduced answer is cached a minute at most ([`f64bc97`](https://github.com/internetdata/sdk-python-fastapi/commit/f64bc979d198fa6e7705a5b9fe94f7d3b2faedb9))

## 1.0.2 - 2026-11-19

### Fixes

- Require internetdata 2.15.1: cap_reached on a paid answer past its overage cap ([`36d9659`](https://github.com/internetdata/sdk-python-fastapi/commit/36d9659c67ea3193e223618051966bd1089e38e0))

## 1.0.1 - 2026-11-14

### Fixes

- Require internetdata 2.12.1: a 403 can mean the key lacks the ip.lookup scope ([`287aecf`](https://github.com/internetdata/sdk-python-fastapi/commit/287aecf8bc8ce5046731b31ba9b08f76f0058e72))

## 1.0.0 - 2026-11-14

### Features

- Attach the visitor's InternetData record to every request, read with `lookup(request)`, as pure ASGI middleware for FastAPI, Starlette and Litestar: the location, the network and the company behind the address, and the anonymity and hosting flags your plan serves ([`68f2916`](https://github.com/internetdata/sdk-python-fastapi/commit/68f2916e9dc33f397747eec3375d08b2f4911f33))
- Refuse a request with a `block_condition` written in the shape of a result, by country, network type, anonymity or any other member, with 403 or an `on_blocked` of your own ([`68f2916`](https://github.com/internetdata/sdk-python-fastapi/commit/68f2916e9dc33f397747eec3375d08b2f4911f33))
- Refuse one FastAPI endpoint, router or app with the `block_if` dependency, judging the answer the middleware already attached ([`68f2916`](https://github.com/internetdata/sdk-python-fastapi/commit/68f2916e9dc33f397747eec3375d08b2f4911f33))
- Choose where the client address comes from: `request.client.host` by default, `xff_ip_selector`, `header_ip_selector` for a header your edge writes, or a callable of your own ([`68f2916`](https://github.com/internetdata/sdk-python-fastapi/commit/68f2916e9dc33f397747eec3375d08b2f4911f33))
- Fail open on any lookup failure unless `fail_closed` is set, with a 2.5 s bound, no retry and a cache by default ([`68f2916`](https://github.com/internetdata/sdk-python-fastapi/commit/68f2916e9dc33f397747eec3375d08b2f4911f33))
