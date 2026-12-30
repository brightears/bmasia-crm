# Verify Deployment

Comprehensive verification that both backend and frontend are working correctly.

## Verification Steps

Never log in with a password written down in this repository, and don't ask for one in the chat.

### 1. Backend Health Check
```bash
curl -s -o /dev/null -w "%{http_code}\n" "https://bmasia-crm.onrender.com/healthz/"
```
Expected: 200. This only says that the backend is up. Open the same address to see which commit it runs (`commit`).

### 2. Login Is Required
```bash
curl -s -o /dev/null -w "%{http_code}\n" "https://bmasia-crm.onrender.com/api/v1/companies/"
```
Expected: 401

### 3. Sign-in and Database
Ask Norbert to sign in on https://bmasia-crm-frontend.onrender.com and open the companies list. Only look;
don't change or send anything.
Expected: The list loads. If nobody signed in, report this step as not checked.

### 4. Frontend Loads
```bash
curl -s -o /dev/null -w "%{http_code}" "https://bmasia-crm-frontend.onrender.com"
```
Expected: HTTP 200

### 5. Static Assets
Check that React app loads properly by fetching main page

### 6. API Integration
Test that frontend can reach backend:
- CORS headers present
- API URL configured correctly

## Report Format
```
Deployment Verification Report
==============================
✓ Backend API responding
✓ Login required
✓ Sign-in and database working (or: not checked)
✓ Frontend loading
✓ Static assets served
✓ CORS configured

All systems operational!
```

## Troubleshooting
If any check fails:
1. Check Render logs for errors
2. Verify environment variables
3. Check recent deployment status
