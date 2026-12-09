# Green’s website

Static website for Green’s Café, Lounge e Bar in Tondela, served at https://greenbar.pt/.

The root HTML/CSS/JavaScript files and `public/` are the site. `wp-content/uploads/`
contains only eight preserved public menu/project PDFs, not a WordPress runtime.

## Release checks

Use Python 3.12, Node.js 22, and Docker:

```sh
npm ci --ignore-scripts
npx playwright install --with-deps chromium
node --check main.js
python3 scripts/site_package.py package
python3 -m unittest discover -s tests -v
python3 scripts/site_package.py unpack
docker build -t greens-ci-apache -f ci/Dockerfile .
docker run --detach --rm --name greens-ci-apache -p 127.0.0.1:8080:80 -v "$PWD/out/site:/usr/local/apache2/htdocs:ro" greens-ci-apache
python3 scripts/check_http.py
npm run test:browser
docker stop greens-ci-apache
```

Every production push runs these checks and, after deployment has been enabled,
publishes the tested archive through certificate-verified FTPS. Pull requests and
`main` pushes never receive hosting credentials or deploy.

See [the deployment runbook](docs/DEPLOYMENT.md) for owner setup, first cutover,
automatic releases, emergency recovery, and credential rotation. Booking retains
the existing `mailto:geral@greenbar.pt` behavior; no booking server is included.
